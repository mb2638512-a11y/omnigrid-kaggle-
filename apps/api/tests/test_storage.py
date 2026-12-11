from pathlib import Path

import pytest

from app.config import settings
from app.storage import S3ArtifactStore


class FakeS3:
    def __init__(self):
        self.uploads = []
        self.downloads = []

    def upload_file(self, path, bucket, key, ExtraArgs=None):
        self.uploads.append((path, bucket, key, ExtraArgs))

    def head_object(self, Bucket, Key):
        return {"ContentLength": 3}

    def download_file(self, bucket, key, path):
        self.downloads.append((bucket, key, path))
        Path(path).write_bytes(b"abc")

    def generate_presigned_url(self, operation, Params, ExpiresIn):
        return f"https://signed.example/{Params['Bucket']}/{Params['Key']}?ttl={ExpiresIn}"

    def generate_presigned_post(self, **kwargs):
        return {
            "url": "https://signed.example/upload",
            "fields": {"key": kwargs["Key"], "Content-Type": "application/octet-stream", "policy": "signed"},
        }


def test_upload_file_and_directory_to_configured_bucket(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "artifact_s3_bucket", "omnigrid-artifacts")
    monkeypatch.setattr(settings, "artifact_max_file_bytes", 100)
    client = FakeS3()
    store = S3ArtifactStore(client)

    root = tmp_path / "output"
    (root / "nested").mkdir(parents=True)
    (root / "nested" / "result.json").write_text('{"ok":true}')
    single_uri = store.upload_file(root / "nested" / "result.json", "jobs/job-1/result.json")
    uris = store.upload_directory(root, "kaggle/owner/kernel/outputs")

    assert single_uri == "s3://omnigrid-artifacts/jobs/job-1/result.json"
    assert uris == ["s3://omnigrid-artifacts/kaggle/owner/kernel/outputs/nested/result.json"]
    assert len(client.uploads) == 2


def test_storage_rejects_path_traversal_symlinks_and_oversized_files(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "artifact_s3_bucket", "omnigrid-artifacts")
    monkeypatch.setattr(settings, "artifact_max_file_bytes", 3)
    store = S3ArtifactStore(FakeS3())
    source = tmp_path / "large.bin"
    source.write_bytes(b"four")
    with pytest.raises(ValueError, match="size"):
        store.upload_file(source, "safe/file.bin")
    with pytest.raises(ValueError, match="safe relative"):
        store.upload_file(source, "../escape.bin")

    root = tmp_path / "tree"
    root.mkdir()
    (root / "link").symlink_to(source)
    with pytest.raises(ValueError, match="symlinks"):
        store.upload_directory(root, "safe/prefix")


def test_download_requires_configured_bucket_and_size_limit(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "artifact_s3_bucket", "omnigrid-artifacts")
    monkeypatch.setattr(settings, "artifact_max_file_bytes", 10)
    client = FakeS3()
    store = S3ArtifactStore(client)
    with pytest.raises(ValueError, match="configured S3 bucket"):
        store.download_uri("s3://other-bucket/key", tmp_path / "file.bin")
    destination = store.download_uri(
        "s3://omnigrid-artifacts/jobs/job-1/file.bin", tmp_path / "downloaded.bin"
    )
    assert destination.read_bytes() == b"abc"
    assert len(client.downloads) == 1


def test_upload_directory_rejects_symlinked_root(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "artifact_s3_bucket", "omnigrid-artifacts")
    real = tmp_path / "real-output"
    real.mkdir()
    link = tmp_path / "linked-output"
    link.symlink_to(real, target_is_directory=True)
    with pytest.raises(ValueError, match="cannot be a symlink"):
        S3ArtifactStore(FakeS3()).upload_directory(link, "safe/prefix")


def test_default_s3_client_uses_path_style_for_minio(monkeypatch):
    import boto3

    monkeypatch.setattr(settings, "artifact_s3_access_key", "test-access")
    monkeypatch.setattr(settings, "artifact_s3_secret_key", "test-secret")
    monkeypatch.setattr(settings, "artifact_s3_endpoint_url", "http://minio:9000")
    monkeypatch.setattr(settings, "artifact_s3_bucket", "omnigrid-artifacts")
    captured = {}
    client = FakeS3()

    def fake_client(service, **kwargs):
        captured.update(kwargs)
        return client

    monkeypatch.setattr(boto3, "client", fake_client)
    store = S3ArtifactStore()
    assert store.client is client
    assert captured["config"].s3["addressing_style"] == "path"


def test_checkpoint_upload_url_is_https_bucket_scoped_and_size_bounded(monkeypatch):
    monkeypatch.setattr(settings, "artifact_s3_bucket", "omnigrid-artifacts")
    monkeypatch.setattr(settings, "artifact_max_file_bytes", 1024)
    store = S3ArtifactStore(FakeS3())
    result = store.presign_upload("kaggle/jobs/job-1/checkpoints/latest.bin", expires_in=200000)
    assert result["url"] == "https://signed.example/upload"
    assert result["uri"] == "s3://omnigrid-artifacts/kaggle/jobs/job-1/checkpoints/latest.bin"
    assert result["max_bytes"] == 1024
    with pytest.raises(ValueError, match="safe relative"):
        store.presign_upload("../escape.bin")


def test_checkpoint_download_url_is_short_lived_and_bucket_scoped(monkeypatch):
    monkeypatch.setattr(settings, "artifact_s3_bucket", "omnigrid-artifacts")
    monkeypatch.setattr(settings, "artifact_max_file_bytes", 10)
    store = S3ArtifactStore(FakeS3())
    url = store.presign_download(
        "s3://omnigrid-artifacts/checkpoints/model.bin", expires_in=9000
    )
    assert url.endswith("ttl=3600")
    with pytest.raises(ValueError, match="configured S3 bucket"):
        store.presign_download("s3://other-bucket/checkpoints/model.bin")


def test_private_minio_endpoint_cannot_be_used_for_remote_checkpoint_restore(monkeypatch):
    import boto3

    monkeypatch.setattr(settings, "artifact_s3_access_key", "test-access")
    monkeypatch.setattr(settings, "artifact_s3_secret_key", "test-secret")
    monkeypatch.setattr(settings, "artifact_s3_endpoint_url", "http://minio:9000")
    monkeypatch.setattr(settings, "artifact_public_endpoint_url", None)
    monkeypatch.setattr(settings, "artifact_s3_bucket", "omnigrid-artifacts")
    monkeypatch.setattr(boto3, "client", lambda *args, **kwargs: FakeS3())
    store = S3ArtifactStore()
    with pytest.raises(RuntimeError, match="externally reachable HTTPS"):
        store.presign_download("s3://omnigrid-artifacts/checkpoints/model.bin")


def test_public_https_endpoint_is_used_only_for_signed_checkpoint_urls(monkeypatch):
    import boto3

    monkeypatch.setattr(settings, "artifact_s3_access_key", "test-access")
    monkeypatch.setattr(settings, "artifact_s3_secret_key", "test-secret")
    monkeypatch.setattr(settings, "artifact_s3_endpoint_url", "http://minio:9000")
    monkeypatch.setattr(settings, "artifact_public_endpoint_url", "https://artifacts.example")
    monkeypatch.setattr(settings, "artifact_s3_bucket", "omnigrid-artifacts")
    clients = []

    def fake_client(service, **kwargs):
        clients.append(kwargs)
        return FakeS3()

    monkeypatch.setattr(boto3, "client", fake_client)
    store = S3ArtifactStore()
    assert clients[0]["endpoint_url"] == "http://minio:9000"
    assert clients[1]["endpoint_url"] == "https://artifacts.example"
    assert store.presign_download("s3://omnigrid-artifacts/checkpoints/model.bin").startswith(
        "https://signed.example/"
    )
