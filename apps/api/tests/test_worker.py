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
    monkeypatch.setattr(settings, "kaggle_cpu_template_id", "approved-cpu")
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


def test_worker_chains_checkpointed_kaggle_session_with_remaining_budget(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from datetime import datetime, timezone
    from app.providers.base import (
        ExecutionRef, ExecutionStatus, QuotaConfidence, QuotaSnapshot, ResourceKind,
    )
    from app.db import (
        claim_execution_attempt, create_execution_attempt,
        list_execution_attempts, mark_execution_attempt_submitted,
    )

    monkeypatch.setattr(settings, "database_url", None)
    monkeypatch.setattr(settings, "database_path", str(tmp_path / "session-chain.sqlite3"))
    _configure_auto_dispatch(monkeypatch)
    monkeypatch.setattr(settings, "kaggle_checkpointing_enabled", True)
    init_db()

    checkpoint_uri = (
        "s3://omnigrid-artifacts/kaggle/jobs/"
        "00000000-0000-0000-0000-000000000001/checkpoints/latest.bin"
    )

    class FakeProvider:
        def __init__(self):
            self.client = SimpleNamespace(executable=True, configured=lambda: True)
            self.submitted_workloads = []

        async def get_status(self, execution_id):
            return ExecutionStatus(execution_id, "completed")

        async def collect_outputs_with_control(self, execution_id):
            return {
                "artifacts": ["s3://omnigrid-artifacts/kaggle/outputs/result.json"],
                "control": {
                    "schema_version": 1, "job_id": job_id,
                    "status": "checkpointed", "checkpoint_uri": checkpoint_uri,
                },
            }

        async def read_quota(self, resource):
            return QuotaSnapshot(
                provider="kaggle", account_ref="test-owner", resource=resource,
                limit_hours=30, consumed_hours=2, available_hours=28,
                window_resets_at=datetime(2026, 12, 15, tzinfo=timezone.utc),
                observed_at=datetime.now(timezone.utc),
                confidence=QuotaConfidence.VERIFIED, source="test",
            )

        def validate_workload(self, workload):
            assert workload.checkpoint_uri == checkpoint_uri
            assert workload.total_runtime_minutes == 1000
            assert workload.remaining_runtime_minutes == 280
            assert workload.max_runtime_minutes == 280
            return True

        async def submit(self, workload):
            self.submitted_workloads.append(workload)
            return ExecutionRef(
                "kaggle", "test-owner/omnigrid-second-session",
                datetime.now(timezone.utc),
                metadata={"checkpoint_uri": checkpoint_uri, "checkpointing_enabled": True},
            )

    fake = FakeProvider()
    monkeypatch.setattr("app.worker.KaggleKernelProvider", lambda: fake)
    job_id = "00000000-0000-0000-0000-000000000001"
    create_job({
        "id": job_id, "idempotency_key": "long-job-session-chain-001",
        "name": "long-training-job", "resource": "gpu", "payload": {},
        "max_runtime_minutes": 1000, "max_cost_usd": 0,
        "created_at": datetime.now(timezone.utc).isoformat(),
    })
    first, _ = create_execution_attempt(job_id, "kaggle", "long-job-attempt-1")
    dispatcher = "seed-dispatcher"
    assert claim_execution_attempt(first["id"], dispatcher) is not None
    mark_execution_attempt_submitted(
        first["id"], "test-owner/omnigrid-first-session",
        worker_id=dispatcher,
        result={
            "checkpoint_uri": checkpoint_uri,
            "checkpointing_enabled": True,
            "session_runtime_minutes": 720,
            "total_runtime_minutes": 1000,
            "remaining_runtime_minutes": 280,
        },
    )

    result = run_once(holder_id="session-chain-worker")
    attempts = list_execution_attempts(job_id)
    assert result["reconcile"]["continued"] == 1
    assert result["dispatch"]["submitted"] == 1
    assert len(attempts) == 2
    assert attempts[0]["status"] == "submitted"
    assert attempts[0]["provider_execution_id"] == "test-owner/omnigrid-second-session"
    assert attempts[1]["status"] == "succeeded"
    assert attempts[1]["result"]["remaining_runtime_minutes"] == 280
    assert get_job(job_id)["state"] == "running"
    assert fake.submitted_workloads[0].max_runtime_minutes == 280


def test_worker_recovers_failed_kaggle_session_from_last_periodic_checkpoint(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from datetime import datetime, timezone
    from app.providers.base import (
        ExecutionRef, ExecutionStatus, QuotaConfidence, QuotaSnapshot, ResourceKind,
    )
    from app.db import (
        claim_execution_attempt, create_execution_attempt,
        list_execution_attempts, mark_execution_attempt_submitted,
    )

    monkeypatch.setattr(settings, "database_url", None)
    monkeypatch.setattr(settings, "database_path", str(tmp_path / "failed-session-recovery.sqlite3"))
    _configure_auto_dispatch(monkeypatch)
    monkeypatch.setattr(settings, "kaggle_checkpointing_enabled", True)
    init_db()

    job_id = "00000000-0000-0000-0000-000000000002"
    checkpoint_uri = (
        "s3://omnigrid-artifacts/kaggle/jobs/"
        "00000000-0000-0000-0000-000000000002/checkpoints/latest.bin"
    )

    class FakeProvider:
        def __init__(self):
            self.client = SimpleNamespace(executable=True, configured=lambda: True)
            self.submitted_workloads = []

        async def get_status(self, execution_id):
            return ExecutionStatus(execution_id, "failed", message="simulated kernel failure")

        async def collect_outputs_with_control(self, execution_id):
            return {
                "artifacts": ["s3://omnigrid-artifacts/kaggle/outputs/partial.bin"],
                "control": None,
                "checkpoint": {
                    "schema_version": 1, "job_id": job_id,
                    "checkpoint_uri": checkpoint_uri, "size_bytes": 128,
                },
            }

        async def read_quota(self, resource):
            return QuotaSnapshot(
                provider="kaggle", account_ref="test-owner", resource=resource,
                limit_hours=30, consumed_hours=2, available_hours=28,
                window_resets_at=datetime(2026, 12, 15, tzinfo=timezone.utc),
                observed_at=datetime.now(timezone.utc),
                confidence=QuotaConfidence.VERIFIED, source="test",
            )

        def validate_workload(self, workload):
            assert workload.checkpoint_uri == checkpoint_uri
            assert workload.remaining_runtime_minutes == 280
            assert workload.max_runtime_minutes == 280
            return True

        async def submit(self, workload):
            self.submitted_workloads.append(workload)
            return ExecutionRef(
                "kaggle", "test-owner/omnigrid-recovered-session",
                datetime.now(timezone.utc),
                metadata={"checkpoint_uri": checkpoint_uri, "checkpointing_enabled": True},
            )

    fake = FakeProvider()
    monkeypatch.setattr("app.worker.KaggleKernelProvider", lambda: fake)
    create_job({
        "id": job_id, "idempotency_key": "failed-long-job-001",
        "name": "recoverable-training-job", "resource": "gpu", "payload": {},
        "max_runtime_minutes": 1000, "max_cost_usd": 0,
        "created_at": datetime.now(timezone.utc).isoformat(),
    })
    first, _ = create_execution_attempt(job_id, "kaggle", "failed-long-attempt-1")
    dispatcher = "failed-seed-dispatcher"
    assert claim_execution_attempt(first["id"], dispatcher) is not None
    mark_execution_attempt_submitted(
        first["id"], "test-owner/failed-first-session",
        worker_id=dispatcher,
        result={
            "checkpoint_uri": checkpoint_uri,
            "checkpointing_enabled": True,
            "session_runtime_minutes": 720,
            "total_runtime_minutes": 1000,
            "remaining_runtime_minutes": 280,
        },
    )

    result = run_once(holder_id="failed-recovery-worker")
    attempts = list_execution_attempts(job_id)
    assert result["reconcile"]["continued"] == 1
    assert result["dispatch"]["submitted"] == 1
    assert len(attempts) == 2
    assert attempts[0]["status"] == "submitted"
    assert attempts[0]["provider_execution_id"] == "test-owner/omnigrid-recovered-session"
    assert attempts[1]["status"] == "failed"
    assert get_job(job_id)["state"] == "running"


def test_worker_auto_dispatches_cpu_only_when_official_quota_is_verified(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from datetime import datetime, timezone
    from app.providers.base import (
        ExecutionRef, QuotaConfidence, QuotaSnapshot, ResourceKind,
    )

    monkeypatch.setattr(settings, "database_url", None)
    monkeypatch.setattr(settings, "database_path", str(tmp_path / "cpu-auto-dispatch.sqlite3"))
    _configure_auto_dispatch(monkeypatch)
    init_db()

    class FakeProvider:
        def __init__(self):
            self.client = SimpleNamespace(executable=True, configured=lambda: True)

        async def read_quota(self, resource):
            assert resource == ResourceKind.CPU
            return QuotaSnapshot(
                provider="kaggle", account_ref="test-owner", resource=resource,
                limit_hours=30, consumed_hours=2, available_hours=28,
                window_resets_at=datetime(2026, 12, 15, tzinfo=timezone.utc),
                observed_at=datetime.now(timezone.utc),
                confidence=QuotaConfidence.VERIFIED, source="test-official-cpu-quota",
            )

        def validate_workload(self, workload):
            assert workload.resource == ResourceKind.CPU
            assert workload.template_id == "approved-cpu"
            assert workload.max_cost_usd == 0
            return True

        async def submit(self, workload):
            return ExecutionRef(
                "kaggle", "test-owner/omnigrid-cpu-kernel",
                datetime.now(timezone.utc),
            )

    monkeypatch.setattr("app.worker.KaggleKernelProvider", FakeProvider)
    job_id = str(uuid4())
    create_job({
        "id": job_id, "idempotency_key": f"cpu-auto-dispatch-{job_id}",
        "name": "approved-cpu-job", "resource": "cpu",
        "payload": {}, "max_runtime_minutes": 60, "max_cost_usd": 0,
        "created_at": datetime.now(timezone.utc).isoformat(),
    })

    result = run_once(holder_id="cpu-auto-dispatch-worker")
    assert result["dispatch"]["submitted"] == 1
    assert get_job(job_id)["state"] == "running"
