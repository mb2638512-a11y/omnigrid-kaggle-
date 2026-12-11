"""S3-compatible durable artifact storage (AWS S3 or MinIO)."""
import mimetypes
import os
import re
from pathlib import Path, PurePosixPath
from urllib.parse import urlparse

from .config import settings


class S3ArtifactStore:
    def __init__(self, client=None):
        if client is not None:
            self.client = client
            self.presign_client = client
        else:
            if not settings.artifact_s3_access_key or not settings.artifact_s3_secret_key:
                raise RuntimeError("Artifact object-store credentials are not configured")
            import boto3
            from botocore.config import Config
            client_config = Config(s3={"addressing_style": "path"})
            self.client = boto3.client(
                "s3",
                endpoint_url=settings.artifact_s3_endpoint_url,
                aws_access_key_id=settings.artifact_s3_access_key,
                aws_secret_access_key=settings.artifact_s3_secret_key,
                region_name=settings.artifact_s3_region,
                config=client_config,
            )
            if settings.artifact_public_endpoint_url:
                public = urlparse(settings.artifact_public_endpoint_url)
                if public.scheme != "https" or not public.netloc:
                    raise ValueError("Public artifact endpoint must be an HTTPS URL")
                self.presign_client = boto3.client(
                    "s3",
                    endpoint_url=settings.artifact_public_endpoint_url,
                    aws_access_key_id=settings.artifact_s3_access_key,
                    aws_secret_access_key=settings.artifact_s3_secret_key,
                    region_name=settings.artifact_s3_region,
                    config=client_config,
                )
            elif settings.artifact_s3_endpoint_url is None:
                self.presign_client = self.client
            else:
                self.presign_client = None
        self.bucket = settings.artifact_s3_bucket
        if not re.fullmatch(r"[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]", self.bucket):
            raise ValueError("Artifact bucket name is invalid")

    @staticmethod
    def _safe_key(key: str) -> str:
        path = PurePosixPath(key)
        if path.is_absolute() or not path.parts or any(part in {"", ".", ".."} for part in path.parts):
            raise ValueError("Artifact object key must be a safe relative path")
        return str(path)

    def upload_file(self, local_path: str | Path, key: str) -> str:
        # Validate the remote destination before inspecting or reading the local source.
        safe_key = self._safe_key(key)
        path = Path(local_path)
        if not path.is_file() or path.is_symlink():
            raise ValueError("Artifact source must be a regular non-symlink file")
        size = path.stat().st_size
        if size > settings.artifact_max_file_bytes:
            raise ValueError("Artifact exceeds the configured per-file size limit")
        content_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        self.client.upload_file(
            str(path), self.bucket, safe_key,
            ExtraArgs={"ContentType": content_type},
        )
        return f"s3://{self.bucket}/{safe_key}"

    def upload_directory(self, directory: str | Path, prefix: str) -> list[str]:
        source_root = Path(directory)
        if source_root.is_symlink():
            raise ValueError("Artifact output directory cannot be a symlink")
        root = source_root.resolve(strict=True)
        if not root.is_dir():
            raise ValueError("Artifact output path must be a directory")
        safe_prefix = self._safe_key(prefix)
        objects = []
        total = 0
        for current, dirs, files in os.walk(root, followlinks=False):
            current_path = Path(current)
            if any((current_path / name).is_symlink() for name in dirs + files):
                raise ValueError("Artifact output cannot contain symlinks")
            dirs[:] = sorted(dirs)
            for filename in sorted(files):
                path = current_path / filename
                if not path.is_file():
                    continue
                total += path.stat().st_size
                if len(objects) >= 1000:
                    raise ValueError("Artifact output contains more than 1000 files")
                if total > settings.artifact_max_file_bytes * 4:
                    raise ValueError("Artifact output exceeds the configured aggregate size limit")
                relative = path.relative_to(root).as_posix()
                objects.append(self.upload_file(path, f"{safe_prefix}/{relative}"))
        return objects

    def presign_download(self, uri: str, expires_in: int = 900) -> str:
        parsed = urlparse(uri)
        if parsed.scheme != "s3" or parsed.netloc != self.bucket:
            raise ValueError("Checkpoint URI must reference the configured S3 bucket")
        key = self._safe_key(parsed.path.lstrip("/"))
        metadata = self.client.head_object(Bucket=self.bucket, Key=key)
        if metadata.get("ContentLength", 0) > settings.artifact_max_file_bytes:
            raise ValueError("Checkpoint exceeds the configured per-file size limit")
        if self.presign_client is None:
            raise RuntimeError(
                "Checkpoint restore requires OMNIGRID_ARTIFACT_PUBLIC_ENDPOINT_URL "
                "to be an externally reachable HTTPS endpoint."
            )
        return self.presign_client.generate_presigned_url(
            "get_object",
            Params={"Bucket": self.bucket, "Key": key},
            ExpiresIn=max(60, min(expires_in, 3600)),
        )

    def presign_upload(self, key: str, expires_in: int = 3600) -> dict:
        """Create a size-bounded HTTPS form upload for a Kaggle checkpoint."""
        safe_key = self._safe_key(key)
        if self.presign_client is None:
            raise RuntimeError(
                "Checkpoint upload requires OMNIGRID_ARTIFACT_PUBLIC_ENDPOINT_URL "
                "to be an externally reachable HTTPS endpoint."
            )
        max_bytes = max(1, settings.artifact_max_file_bytes)
        response = self.presign_client.generate_presigned_post(
            Bucket=self.bucket,
            Key=safe_key,
            Fields={"Content-Type": "application/octet-stream"},
            Conditions=[
                {"Content-Type": "application/octet-stream"},
                ["content-length-range", 1, max_bytes],
            ],
            ExpiresIn=max(60, min(expires_in, 86400)),
        )
        return {
            "url": response["url"],
            "fields": response["fields"],
            "uri": f"s3://{self.bucket}/{safe_key}",
            "max_bytes": max_bytes,
        }

    def download_uri(self, uri: str, destination: str | Path) -> Path:
        parsed = urlparse(uri)
        if parsed.scheme != "s3" or parsed.netloc != self.bucket:
            raise ValueError("Artifact URI must reference the configured S3 bucket")
        key = self._safe_key(parsed.path.lstrip("/"))
        metadata = self.client.head_object(Bucket=self.bucket, Key=key)
        if metadata.get("ContentLength", 0) > settings.artifact_max_file_bytes:
            raise ValueError("Artifact exceeds the configured per-file size limit")
        target = Path(destination)
        if target.is_symlink():
            raise ValueError("Artifact download destination cannot be a symlink")
        target.parent.mkdir(parents=True, exist_ok=True)
        self.client.download_file(self.bucket, key, str(target))
        return target
