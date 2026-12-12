import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.providers.base import ResourceKind, WorkloadRequest
from app.providers.kaggle_cli import KaggleCLIProvider


@pytest.mark.asyncio
async def test_kaggle_submit_builds_kernel_metadata_and_runs_with_accelerator():
    calls = []

    async def runner(args, cwd, env, timeout):
        calls.append((args, cwd, env, timeout))
        metadata_path = Path(cwd) / "kernel-metadata.json"
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
        assert metadata["id"] == "mustafa/model-train"
        assert metadata["enable_gpu"] is True
        assert env["KAGGLE_API_TOKEN"] == "kaggle-token"
        return SimpleNamespace(returncode=0, stdout="Kernel pushed", stderr="")

    provider = KaggleCLIProvider("kaggle-token", "mustafa", runner=runner)
    request = WorkloadRequest(
        job_id="model-train", resource=ResourceKind.GPU, max_runtime_minutes=60,
        payload={"code": "print('hello')", "accelerator": "NvidiaTeslaT4"},
    )
    ref = await provider.submit(request)
    assert ref.execution_id == "mustafa/model-train"
    assert calls[0][0][:3] == ["kernels", "push", "-p"]
    assert "--accelerator" in calls[0][0]
    assert "NvidiaTeslaT4" in calls[0][0]


@pytest.mark.asyncio
async def test_kaggle_quota_reads_official_cli_json():
    async def runner(args, cwd, env, timeout):
        return SimpleNamespace(
            returncode=0,
            stdout=json.dumps({"gpu": {"used_hours": 5, "limit_hours": 30, "remaining_hours": 25}}),
            stderr="",
        )

    provider = KaggleCLIProvider("kaggle-token", "mustafa", runner=runner)
    quota = await provider.read_quota(ResourceKind.GPU)
    assert quota.confidence.value == "verified"
    assert quota.consumed_hours == 5
    assert quota.limit_hours == 30
    assert quota.available_hours == 25


@pytest.mark.asyncio
async def test_kaggle_status_logs_and_cancel_capability():
    async def runner(args, cwd, env, timeout):
        if args[:2] == ["kernels", "status"]:
            return SimpleNamespace(returncode=0, stdout='owner/job has status "KernelWorkerStatus.RUNNING"', stderr="")
        if args[:2] == ["kernels", "logs"]:
            return SimpleNamespace(returncode=0, stdout="training log", stderr="")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    provider = KaggleCLIProvider("kaggle-token", "owner", runner=runner)
    assert (await provider.get_status("owner/job")).state == "running"
    assert await provider.get_logs("owner/job") == "training log"
    assert await provider.cancel("owner/job") is False


@pytest.mark.asyncio
async def test_kaggle_rejects_timeout_beyond_provider_limit():
    async def runner(args, cwd, env, timeout):
        return SimpleNamespace(returncode=0, stdout="ok", stderr="")

    provider = KaggleCLIProvider("kaggle-token", "owner", runner=runner)
    request = WorkloadRequest(
        job_id="long-job", resource=ResourceKind.TPU, max_runtime_minutes=10 * 60,
        payload={"code": "print(1)"},
    )
    with pytest.raises(ValueError):
        await provider.submit(request)
