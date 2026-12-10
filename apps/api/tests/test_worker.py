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
