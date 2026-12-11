import asyncio
import json
from pathlib import Path

import pytest

from app.config import settings
from app.kaggle_cli import CommandResult
from app.providers.base import QuotaConfidence, ResourceKind, WorkloadRequest
from app.providers.kaggle import KaggleKernelProvider


class FakeKaggleCLI:
    executable = "/usr/bin/kaggle"

    def __init__(self, missing_before_push=False, quota_output=None, control_manifest=None):
        self.calls = []
        self.missing_before_push = missing_before_push
        self.checked_missing = False
        self.quota_output = quota_output
        self.control_manifest = control_manifest

    def configured(self):
        return True

    async def run(self, args, timeout=None):
        self.calls.append((args, timeout))
        if args[:3] == ["quota", "--format", "json"]:
            if self.quota_output is None:
                return CommandResult(False, 1, "", "quota unavailable")
            return CommandResult(True, 0, self.quota_output, "")
        if args[:2] == ["kernels", "status"] and self.missing_before_push and not self.checked_missing:
            self.checked_missing = True
            return CommandResult(False, 1, "", "404 Not Found")
        if args[:2] == ["kernels", "push"]:
            folder = Path(args[args.index("--path") + 1])
            metadata = json.loads((folder / "kernel-metadata.json").read_text())
            assert metadata["is_private"] is True
            assert metadata["id"].startswith("test-owner/omnigrid-")
            assert (folder / metadata["code_file"]).is_file()
            job_context = json.loads((folder / "omnigrid-job.json").read_text())
            assert job_context["parameters"] == {"input_uri": "s3://test/input"}
            assert job_context["output_prefix"].startswith("kaggle/test-owner/")
            return CommandResult(True, 0, "pushed", "")
        if args[:2] == ["kernels", "status"]:
            return CommandResult(True, 0, "Kernel is currently running", "")
        if args[:2] == ["kernels", "logs"]:
            return CommandResult(True, 0, "training started", "")
        if args[:2] == ["kernels", "output"]:
            folder = Path(args[args.index("--path") + 1])
            (folder / "result.txt").write_text("saved output")
            if self.control_manifest is not None:
                (folder / "omnigrid-control.json").write_text(json.dumps(self.control_manifest))
            return CommandResult(True, 0, "downloaded", "")
        return CommandResult(False, 1, "", "unsupported")


def workload(template_id="approved-cpu"):
    return WorkloadRequest(
        job_id="12345678-1234-5678-1234-567812345678",
        resource=ResourceKind.CPU,
        max_runtime_minutes=30,
        max_cost_usd=0,
        idempotency_key="attempt-unique-key",
        template_id=template_id,
        payload={"input_uri": "s3://test/input"},
    )


def prepare_settings(monkeypatch, tmp_path):
    template_root = tmp_path / "templates"
    template = template_root / "approved-cpu"
    template.mkdir(parents=True)
    (template / "kernel.py").write_text("print('approved template')\n")
    (template / "kernel-metadata.json").write_text(json.dumps({
        "id": "old-owner/old-kernel",
        "title": "Approved CPU Template",
        "code_file": "kernel.py",
        "language": "python",
        "kernel_type": "script",
        "is_private": False,
    }))
    monkeypatch.setattr(settings, "kaggle_dispatch_enabled", True)
    monkeypatch.setattr(settings, "kaggle_kernel_template_root", str(template_root))
    monkeypatch.setattr(settings, "kaggle_kernel_owner", "test-owner")
    monkeypatch.setattr(settings, "kaggle_max_cpu_gpu_minutes", 120)


def test_kaggle_submit_uses_only_private_preapproved_template(monkeypatch, tmp_path):
    prepare_settings(monkeypatch, tmp_path)
    client = FakeKaggleCLI(missing_before_push=True)
    provider = KaggleKernelProvider(client)
    ref = asyncio.run(provider.submit(workload()))
    assert ref.provider == "kaggle"
    assert ref.execution_id.startswith("test-owner/omnigrid-12345678-")
    args, timeout = client.calls[1]
    assert args[:3] == ["kernels", "push", "--path"]
    assert "--timeout" in args
    assert timeout == settings.kaggle_command_timeout_seconds


def test_kaggle_dispatch_is_disabled_by_default(monkeypatch):
    monkeypatch.setattr(settings, "kaggle_dispatch_enabled", False)
    with pytest.raises(RuntimeError, match="disabled"):
        asyncio.run(KaggleKernelProvider(FakeKaggleCLI()).submit(workload()))


def test_kaggle_template_path_escape_is_rejected(monkeypatch, tmp_path):
    prepare_settings(monkeypatch, tmp_path)
    (tmp_path / "outside").mkdir()
    (tmp_path / "templates" / "escape").symlink_to(tmp_path / "outside")
    with pytest.raises(ValueError, match="inside"):
        KaggleKernelProvider(FakeKaggleCLI())._prepare_template(workload("escape"))


def test_kaggle_status_and_logs_use_official_cli(monkeypatch):
    client = FakeKaggleCLI()
    provider = KaggleKernelProvider(client)
    status = asyncio.run(provider.get_status("test-owner/example-kernel"))
    logs = asyncio.run(provider.get_logs("test-owner/example-kernel"))
    assert status.state == "running"
    assert logs == "training started"
    assert asyncio.run(provider.cancel("test-owner/example-kernel")) is False


def test_kaggle_submit_reconciles_existing_kernel_without_duplicate_push(monkeypatch, tmp_path):
    prepare_settings(monkeypatch, tmp_path)
    client = FakeKaggleCLI()
    ref = asyncio.run(KaggleKernelProvider(client).submit(workload()))
    assert ref.execution_id.startswith("test-owner/omnigrid-")
    assert len(client.calls) == 1
    assert client.calls[0][0][:2] == ["kernels", "status"]


def test_kaggle_quota_json_is_parsed_as_verified_hours():
    output = json.dumps([{
        "resource": "GPU",
        "used": "5.00h",
        "remaining": "25.00h",
        "total": "30.00h",
        "refreshAt": "2026-12-15T00:00:00+00:00",
    }])
    snapshot = asyncio.run(
        KaggleKernelProvider(FakeKaggleCLI(quota_output=output)).read_quota(ResourceKind.GPU)
    )
    assert snapshot.confidence == QuotaConfidence.VERIFIED
    assert snapshot.consumed_hours == 5
    assert snapshot.available_hours == 25
    assert snapshot.limit_hours == 30


def test_kaggle_cpu_quota_is_used_only_when_official_cli_reports_it():
    output = json.dumps([{
        "resource": "CPU", "used": "10h", "remaining": "20h", "total": "30h",
        "refreshAt": "2026-12-15T00:00:00+00:00",
    }])
    snapshot = asyncio.run(
        KaggleKernelProvider(FakeKaggleCLI(quota_output=output)).read_quota(ResourceKind.CPU)
    )
    assert snapshot.confidence == QuotaConfidence.VERIFIED
    assert snapshot.available_hours == 20


def test_kaggle_quota_missing_or_unparseable_stays_unknown():
    provider = KaggleKernelProvider(FakeKaggleCLI(quota_output="No quota information available"))
    snapshot = asyncio.run(provider.read_quota(ResourceKind.TPU))
    assert snapshot.confidence == QuotaConfidence.UNKNOWN
    assert snapshot.available_hours is None

    cpu = asyncio.run(provider.read_quota(ResourceKind.CPU))
    assert cpu.confidence == QuotaConfidence.UNKNOWN


class FakeArtifactStore:
    def __init__(self):
        self.calls = []

    def presign_download(self, uri, expires_in=900):
        return f"https://signed.example/checkpoint?ttl={expires_in}"

    def presign_upload(self, key, expires_in=3600):
        return {
            "url": "https://signed.example/upload",
            "fields": {"key": key, "policy": "signed"},
            "uri": f"s3://omnigrid-artifacts/{key}",
            "max_bytes": settings.artifact_max_file_bytes,
        }

    def upload_directory(self, directory, prefix):
        files = sorted(path.name for path in Path(directory).iterdir() if path.is_file())
        self.calls.append((prefix, files))
        return [f"s3://omnigrid-artifacts/{prefix}/{name}" for name in files]


def test_kaggle_output_download_is_persisted_to_artifact_store():
    store = FakeArtifactStore()
    provider = KaggleKernelProvider(FakeKaggleCLI(), store=store)
    artifacts = asyncio.run(provider.collect_outputs("test-owner/example-kernel"))
    assert artifacts == [
        "s3://omnigrid-artifacts/kaggle/test-owner/example-kernel/outputs/result.txt"
    ]
    assert store.calls[0][1] == ["result.txt"]


def test_kaggle_output_collection_parses_checkpoint_control_manifest():
    store = FakeArtifactStore()
    control = {
        "schema_version": 1, "job_id": "job-1",
        "status": "checkpointed",
        "checkpoint_uri": "s3://omnigrid-artifacts/kaggle/jobs/job-1/checkpoints/latest.bin",
    }
    provider = KaggleKernelProvider(
        FakeKaggleCLI(control_manifest=control), store=store
    )
    result = asyncio.run(
        provider.collect_outputs_with_control("test-owner/example-kernel")
    )
    assert result["control"] == control
    assert any(uri.endswith("/omnigrid-control.json") for uri in result["artifacts"])


def test_checkpoint_context_requires_reviewed_internet_enabled_template(monkeypatch, tmp_path):
    from dataclasses import replace

    prepare_settings(monkeypatch, tmp_path)
    monkeypatch.setattr(settings, "kaggle_checkpointing_enabled", True)
    template_code = tmp_path / "templates" / "approved-cpu" / "kernel.py"
    template_code.write_text(
        "from omnigrid_runtime import OmniGridRuntime\n"
        "runtime.restore_checkpoint('state.bin')\n"
        "runtime.prepare_continuation(save_state)\n"
        "runtime.mark_completed()\n"
    )
    work = workload()
    work = replace(work, checkpoint_uri="s3://omnigrid-artifacts/checkpoints/model.bin")
    provider = KaggleKernelProvider(FakeKaggleCLI(), store=FakeArtifactStore())
    with pytest.raises(ValueError, match="internet-enabled"):
        provider._prepare_template(work)

    template_meta = tmp_path / "templates" / "approved-cpu" / "kernel-metadata.json"
    metadata = json.loads(template_meta.read_text())
    metadata["enable_internet"] = True
    template_meta.write_text(json.dumps(metadata))
    temp, _, workdir = provider._prepare_template(work)
    try:
        context = json.loads((workdir / "omnigrid-job.json").read_text())
        assert context["checkpoint_download_url"] == "https://signed.example/checkpoint?ttl=3600"
    finally:
        temp.cleanup()


def test_checkpoint_upload_context_injects_runtime_and_stable_checkpoint_uri(monkeypatch, tmp_path):
    prepare_settings(monkeypatch, tmp_path)
    monkeypatch.setattr(settings, "kaggle_checkpointing_enabled", True)
    monkeypatch.setattr(settings, "artifact_s3_bucket", "omnigrid-artifacts")
    template = tmp_path / "templates" / "approved-cpu"
    metadata_path = template / "kernel-metadata.json"
    metadata = json.loads(metadata_path.read_text())
    metadata["enable_internet"] = True
    metadata_path.write_text(json.dumps(metadata))
    runtime_dir = tmp_path / "templates" / "runtime"
    runtime_dir.mkdir()
    runtime_source = runtime_dir / "omnigrid_runtime.py"
    runtime_source.write_text("# trusted runtime helper\n")
    (template / "kernel.py").write_text(
        "from omnigrid_runtime import OmniGridRuntime\n"
        "runtime.restore_checkpoint('state.bin')\n"
        "runtime.prepare_continuation(save_state)\n"
        "runtime.mark_completed()\n"
    )
    from dataclasses import replace
    long_workload = replace(
        workload(), max_runtime_minutes=120,
        total_runtime_minutes=240, remaining_runtime_minutes=240,
    )

    store = FakeArtifactStore()
    provider = KaggleKernelProvider(FakeKaggleCLI(), store=store)
    temp, _, workdir = provider._prepare_template(long_workload)
    try:
        context = json.loads((workdir / "omnigrid-job.json").read_text())
        assert context["checkpointing_enabled"] is True
        assert context["checkpoint_uri"] == (
            "s3://omnigrid-artifacts/kaggle/jobs/"
            "12345678-1234-5678-1234-567812345678/checkpoints/latest.bin"
        )
        assert context["checkpoint_upload"]["url"] == "https://signed.example/upload"
        assert context["checkpoint_interval_seconds"] == settings.kaggle_checkpoint_interval_seconds
        assert (workdir / "omnigrid_runtime.py").read_text() == "# trusted runtime helper\n"
    finally:
        temp.cleanup()


def test_long_kaggle_workload_requires_and_prepares_checkpoint_protocol(monkeypatch, tmp_path):
    from dataclasses import replace

    prepare_settings(monkeypatch, tmp_path)
    monkeypatch.setattr(settings, "kaggle_checkpointing_enabled", True)
    template = tmp_path / "templates" / "approved-cpu"
    metadata_path = template / "kernel-metadata.json"
    metadata = json.loads(metadata_path.read_text())
    metadata["enable_internet"] = True
    metadata_path.write_text(json.dumps(metadata))
    (template / "kernel.py").write_text(
        "from omnigrid_runtime import OmniGridRuntime\n"
        "runtime = OmniGridRuntime()\n"
        "runtime.restore_checkpoint('state.bin')\n"
        "runtime.prepare_continuation(save_state)\n"
        "runtime.mark_completed()\n"
    )
    long_workload = replace(
        workload(),
        max_runtime_minutes=120,
        total_runtime_minutes=240,
        remaining_runtime_minutes=240,
    )
    provider = KaggleKernelProvider(FakeKaggleCLI(), store=FakeArtifactStore())
    temp, _, workdir = provider._prepare_template(long_workload)
    try:
        context = json.loads((workdir / "omnigrid-job.json").read_text())
        assert context["max_runtime_minutes"] == 120
        assert context["total_runtime_minutes"] == 240
        assert context["remaining_runtime_minutes"] == 240
        assert context["checkpointing_enabled"] is True
    finally:
        temp.cleanup()


def test_kaggle_quota_mismatched_used_and_remaining_is_unknown():
    output = json.dumps([{
        "resource": "GPU", "used": "5h", "remaining": "24h", "total": "30h",
        "refreshAt": "2026-12-15T00:00:00+00:00",
    }])
    snapshot = asyncio.run(
        KaggleKernelProvider(FakeKaggleCLI(quota_output=output)).read_quota(ResourceKind.GPU)
    )
    assert snapshot.confidence == QuotaConfidence.UNKNOWN
    assert snapshot.available_hours is None


def test_kaggle_quota_inconsistent_totals_remain_unknown():
    output = json.dumps([{
        "resource": "GPU", "used": "5h", "remaining": "25h", "total": "20h",
        "refreshAt": "2026-12-15T00:00:00+00:00",
    }])
    snapshot = asyncio.run(
        KaggleKernelProvider(FakeKaggleCLI(quota_output=output)).read_quota(ResourceKind.GPU)
    )
    assert snapshot.confidence == QuotaConfidence.UNKNOWN
    assert snapshot.available_hours is None
