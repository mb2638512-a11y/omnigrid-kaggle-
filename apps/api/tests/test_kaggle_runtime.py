import importlib.util
import json
import sys
from pathlib import Path
from types import SimpleNamespace


RUNTIME_PATH = Path(__file__).resolve().parents[3] / "provider-templates" / "kaggle" / "runtime" / "omnigrid_runtime.py"


def load_runtime_module():
    spec = importlib.util.spec_from_file_location("omnigrid_runtime_test", RUNTIME_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_runtime_uploads_checkpoint_and_writes_manifest(tmp_path, monkeypatch):
    module = load_runtime_module()
    checkpoint = tmp_path / "state.bin"
    checkpoint.write_bytes(b"checkpoint-state")
    monkeypatch.chdir(tmp_path)
    calls = {}

    class Response:
        status_code = 204
        text = ""

    def fake_post(url, data, files, timeout):
        calls.update({"url": url, "data": data, "filename": files["file"][0], "timeout": timeout})
        assert files["file"][1].read() == b"checkpoint-state"
        return Response()

    monkeypatch.setitem(sys.modules, "requests", SimpleNamespace(post=fake_post))
    context = {
        "job_id": "job-1",
        "max_runtime_minutes": 720,
        "checkpointing_enabled": True,
        "checkpoint_max_file_bytes": 1024,
        "checkpoint_upload": {
            "url": "https://signed.example/upload",
            "fields": {"key": "kaggle/jobs/job-1/checkpoints/latest.bin"},
            "uri": "s3://omnigrid-artifacts/kaggle/jobs/job-1/checkpoints/latest.bin",
        },
    }
    context_path = tmp_path / "omnigrid-job.json"
    context_path.write_text(json.dumps(context))
    runtime = module.OmniGridRuntime(context_path)
    uri = runtime.upload_checkpoint(checkpoint)

    assert uri == context["checkpoint_upload"]["uri"]
    assert calls["url"] == "https://signed.example/upload"
    assert calls["filename"] == "state.bin"
    manifest = json.loads((tmp_path / "omnigrid-checkpoint.json").read_text())
    assert manifest["checkpoint_uri"] == uri
    assert manifest["size_bytes"] == len(b"checkpoint-state")


def test_runtime_restores_checkpoint_atomically_and_respects_size_limit(tmp_path, monkeypatch):
    module = load_runtime_module()

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def raise_for_status(self):
            return None

        def iter_content(self, chunk_size):
            yield b"restored-"
            yield b"state"

    monkeypatch.setitem(sys.modules, "requests", SimpleNamespace(
        get=lambda *args, **kwargs: Response()
    ))
    context = {
        "max_runtime_minutes": 720,
        "checkpoint_max_file_bytes": 100,
        "checkpoint_download_url": "https://signed.example/download",
    }
    context_path = tmp_path / "omnigrid-job.json"
    context_path.write_text(json.dumps(context))
    target = tmp_path / "resume" / "checkpoint.bin"
    runtime = module.OmniGridRuntime(context_path)

    assert runtime.restore_checkpoint(target) is True
    assert target.read_bytes() == b"restored-state"
    assert not target.with_name(target.name + ".omnigrid-part").exists()


def test_runtime_does_not_restore_when_no_checkpoint_is_provided(tmp_path):
    module = load_runtime_module()
    context_path = tmp_path / "omnigrid-job.json"
    context_path.write_text(json.dumps({"max_runtime_minutes": 60}))
    runtime = module.OmniGridRuntime(context_path)
    assert runtime.restore_checkpoint(tmp_path / "none.bin") is False

def test_runtime_marks_checkpointed_continuation_and_completion(tmp_path, monkeypatch):
    module = load_runtime_module()
    monkeypatch.chdir(tmp_path)
    checkpoint = tmp_path / "resume.bin"
    checkpoint.write_bytes(b"resume")
    class Response:
        status_code = 204
        text = ""
    monkeypatch.setitem(sys.modules, "requests", SimpleNamespace(
        post=lambda *args, **kwargs: Response()
    ))
    context = {
        "job_id": "job-2", "max_runtime_minutes": 720,
        "total_runtime_minutes": 1440, "remaining_runtime_minutes": 1440,
        "checkpointing_enabled": True, "checkpoint_max_file_bytes": 100,
        "checkpoint_upload": {
            "url": "https://signed.example/upload", "fields": {},
            "uri": "s3://omnigrid-artifacts/kaggle/jobs/job-2/checkpoints/latest.bin",
        },
    }
    context_path = tmp_path / "omnigrid-job.json"
    context_path.write_text(json.dumps(context))
    runtime = module.OmniGridRuntime(context_path)
    uri = runtime.prepare_continuation(lambda: checkpoint)
    control = json.loads((tmp_path / "omnigrid-control.json").read_text())
    assert uri == context["checkpoint_upload"]["uri"]
    assert control["status"] == "checkpointed"
    assert control["checkpoint_uri"] == uri

    completed = runtime.mark_completed()
    assert completed["status"] == "completed"
    assert json.loads((tmp_path / "omnigrid-control.json").read_text())["status"] == "completed"
