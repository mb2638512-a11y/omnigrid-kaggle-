from datetime import datetime, timezone
from uuid import uuid4

from app.config import settings
from app.db import create_job, get_job, init_db, claim_outbox_events, list_workers, list_execution_attempts
from app.worker import run_once


def test_worker_reconciles_job_but_never_dispatches_without_verified_provider(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(settings, "database_url", None)
    monkeypatch.setattr(settings, "database_path", str(tmp_path / "worker.sqlite3"))
    init_db()

    job_id = str(uuid4())
    job, created = create_job({
        "id": job_id,
        "idempotency_key": f"worker-test-{job_id}",
        "name": "worker-safe-test",
        "resource": "gpu",
        "payload": {"artifact_uri": "s3://test/artifact"},
        "max_runtime_minutes": 30,
        "max_cost_usd": 0,
        "created_at": datetime.now(timezone.utc).isoformat(),
    })
    assert created is True

    result = run_once(holder_id="test-worker")
    assert result["lease_acquired"] is True
    assert result["claimed"] == 1
    assert result["acknowledged"] == 1
    assert result["retried"] == 0
    assert result["dispatch_enabled"] is False

    stored = get_job(job_id)
    assert stored["state"] == "queued"
    # No outbox event is left claimed after successful reconciliation.
    assert claim_outbox_events("second-worker", limit=10) == []
    workers = list_workers()
    assert len(workers) == 1
    assert workers[0]["worker_id"] == "test-worker"
    assert workers[0]["health"] == "online"


def test_execution_attempt_ledger_starts_empty_and_is_job_scoped(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "database_url", None)
    monkeypatch.setattr(settings, "database_path", str(tmp_path / "attempts.sqlite3"))
    init_db()

    job_id = str(uuid4())
    job, created = create_job({
        "id": job_id,
        "idempotency_key": f"attempt-test-{job_id}",
        "name": "attempt-ledger-test",
        "resource": "cpu",
        "payload": {},
        "created_at": datetime.now(timezone.utc).isoformat(),
    })
    assert created is True
    assert list_execution_attempts(job_id) == []
    assert list_execution_attempts(str(uuid4())) == []


def _configure_auto_dispatch(monkeypatch):
    monkeypatch.setattr(settings, "kaggle_dispatch_enabled", True)
    monkeypatch.setattr(settings, "kaggle_auto_dispatch_enabled", True)
    monkeypatch.setattr(settings, "kaggle_kernel_template_root", "/approved/templates")
    monkeypatch.setattr(settings, "kaggle_kernel_owner", "test-owner")
    monkeypatch.setattr(settings, "kaggle_gpu_template_id", "approved-gpu")
    monkeypatch.setattr(settings, "kaggle_gpu_accelerator", "NVIDIA Tesla T4")
    monkeypatch.setattr(settings, "kaggle_max_cpu_gpu_minutes", 720)


def test_worker_auto_dispatches_only_verified_zero_cost_gpu_jobs(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from datetime import datetime, timezone
    from app.providers.base import (
        ExecutionRef, QuotaConfidence, QuotaSnapshot, ResourceKind,
    )
    from app.db import list_execution_attempts

    monkeypatch.setattr(settings, "database_url", None)
    monkeypatch.setattr(settings, "database_path", str(tmp_path / "auto-dispatch.sqlite3"))
    _configure_auto_dispatch(monkeypatch)
    init_db()

    class FakeProvider:
        def __init__(self):
            self.client = SimpleNamespace(executable=True, configured=lambda: True)

        async def read_quota(self, resource):
            return QuotaSnapshot(
                provider="kaggle", account_ref="test-owner", resource=resource,
                limit_hours=30, consumed_hours=2, available_hours=28,
                window_resets_at=datetime(2026, 12, 15, tzinfo=timezone.utc),
                observed_at=datetime.now(timezone.utc),
                confidence=QuotaConfidence.VERIFIED, source="test",
            )

        def validate_workload(self, workload):
            assert workload.template_id == "approved-gpu"
            assert workload.max_cost_usd == 0
            return True

        async def submit(self, workload):
            return ExecutionRef(
                "kaggle", "test-owner/omnigrid-test-kernel",
                datetime.now(timezone.utc),
            )

    monkeypatch.setattr("app.worker.KaggleKernelProvider", FakeProvider)
    job_id = str(uuid4())
    create_job({
        "id": job_id, "idempotency_key": f"auto-dispatch-{job_id}",
        "name": "approved-gpu-job", "resource": "gpu",
        "payload": {"input_uri": "s3://omnigrid-artifacts/input.bin"},
        "max_runtime_minutes": 60, "max_cost_usd": 0,
        "created_at": datetime.now(timezone.utc).isoformat(),
    })

    result = run_once(holder_id="auto-dispatch-worker")
    assert result["dispatch_enabled"] is True
    assert result["dispatch"]["submitted"] == 1
    stored = get_job(job_id)
    assert stored["state"] == "running"
    attempts = list_execution_attempts(job_id)
    assert len(attempts) == 1
    assert attempts[0]["status"] == "submitted"
    assert attempts[0]["provider_execution_id"] == "test-owner/omnigrid-test-kernel"


def test_worker_auto_dispatch_keeps_job_queued_when_quota_is_unknown(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from datetime import datetime, timezone
    from app.providers.base import QuotaConfidence, QuotaSnapshot, ResourceKind

    monkeypatch.setattr(settings, "database_url", None)
    monkeypatch.setattr(settings, "database_path", str(tmp_path / "unknown-quota.sqlite3"))
    _configure_auto_dispatch(monkeypatch)
    init_db()

    class FakeProvider:
        def __init__(self):
            self.client = SimpleNamespace(executable=True, configured=lambda: True)

        async def read_quota(self, resource):
            return QuotaSnapshot(
                provider="kaggle", account_ref="test-owner", resource=resource,
                limit_hours=None, consumed_hours=None, available_hours=None,
                window_resets_at=None, observed_at=datetime.now(timezone.utc),
                confidence=QuotaConfidence.UNKNOWN, source="test-unknown",
            )

        def validate_workload(self, workload):
            raise AssertionError("Unknown quota must block before template preflight")

    monkeypatch.setattr("app.worker.KaggleKernelProvider", FakeProvider)
    job_id = str(uuid4())
    create_job({
        "id": job_id, "idempotency_key": f"unknown-quota-{job_id}",
        "name": "unknown-quota-job", "resource": "gpu",
        "payload": {}, "max_runtime_minutes": 60, "max_cost_usd": 0,
        "created_at": datetime.now(timezone.utc).isoformat(),
    })

    result = run_once(holder_id="unknown-quota-worker")
    assert result["dispatch"]["blocked"] == 1
    assert get_job(job_id)["state"] == "queued"
