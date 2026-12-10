from datetime import datetime, timezone
from uuid import uuid4

import pytest

from app.config import settings
from app.db import (
    create_execution_attempt,
    claim_execution_attempt,
    connect,
    execution_attempts,
    create_job,
    finish_execution_attempt,
    get_job,
    init_db,
    list_execution_attempts,
    mark_execution_attempt_submitted,
)


def test_attempt_lifecycle_is_idempotent_and_updates_job_atomically(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "database_url", None)
    monkeypatch.setattr(settings, "database_path", str(tmp_path / "attempts.sqlite3"))
    init_db()

    job_id = str(uuid4())
    create_job({
        "id": job_id,
        "idempotency_key": f"attempt-test-{job_id}",
        "name": "attempt-lifecycle",
        "resource": "cpu",
        "payload": {"artifact_uri": "s3://test/input"},
        "max_runtime_minutes": 10,
        "max_cost_usd": 0,
        "created_at": datetime.now(timezone.utc).isoformat(),
    })

    key = f"omnigrid:{job_id}:attempt:1"
    attempt, created = create_execution_attempt(
        job_id, "kaggle", key, worker_id="worker-test"
    )
    assert created is True
    assert attempt["status"] == "prepared"
    assert get_job(job_id)["state"] == "queued"

    duplicate, duplicate_created = create_execution_attempt(
        job_id, "kaggle", key, worker_id="another-worker"
    )
    assert duplicate_created is False
    assert duplicate["id"] == attempt["id"]

    submitted = mark_execution_attempt_submitted(attempt["id"], "owner/kernel-slug")
    assert submitted["status"] == "submitted"
    assert get_job(job_id)["state"] == "running"
    replayed_attempt, replayed_created = create_execution_attempt(
        job_id, "kaggle", key, worker_id="replay-worker"
    )
    assert replayed_created is False
    assert replayed_attempt["id"] == attempt["id"]

    finished = finish_execution_attempt(
        attempt["id"], "succeeded", result={"output_uri": "s3://test/output"}
    )
    assert finished["status"] == "succeeded"
    assert finished["result"] == {"output_uri": "s3://test/output"}
    assert get_job(job_id)["state"] == "completed"
    assert len(list_execution_attempts(job_id)) == 1

    # Replaying the same terminal result is safe; changing it is rejected.
    replay = finish_execution_attempt(attempt["id"], "succeeded")
    assert replay["status"] == "succeeded"
    updated_result = finish_execution_attempt(
        attempt["id"], "succeeded",
        result={"artifacts": ["s3://omnigrid-artifacts/output.txt"], "artifact_collection_complete": True},
    )
    assert updated_result["result"]["artifact_collection_complete"] is True
    with pytest.raises(ValueError):
        finish_execution_attempt(attempt["id"], "failed")


def test_attempt_cannot_be_created_for_missing_job(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "database_url", None)
    monkeypatch.setattr(settings, "database_path", str(tmp_path / "missing.sqlite3"))
    init_db()
    with pytest.raises(ValueError, match="does not exist"):
        create_execution_attempt("missing-job", "kaggle", "idempotency-key")


def test_only_one_active_attempt_can_exist_per_job(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "database_url", None)
    monkeypatch.setattr(settings, "database_path", str(tmp_path / "active-attempt.sqlite3"))
    init_db()
    job_id = str(uuid4())
    create_job({
        "id": job_id,
        "idempotency_key": f"active-attempt-job-{job_id}",
        "name": "single-active-attempt",
        "resource": "gpu",
        "payload": {"template_id": "approved-gpu"},
        "created_at": datetime.now(timezone.utc).isoformat(),
    })
    first, created = create_execution_attempt(job_id, "kaggle", "attempt-key-one")
    second, second_created = create_execution_attempt(job_id, "kaggle", "attempt-key-two")
    assert created is True
    assert second_created is False
    assert first["id"] == second["id"]
    assert len(list_execution_attempts(job_id)) == 1


def test_execution_attempt_dispatch_lease_fences_other_workers(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "database_url", None)
    monkeypatch.setattr(settings, "database_path", str(tmp_path / "attempt-lease.sqlite3"))
    init_db()
    job_id = str(uuid4())
    create_job({
        "id": job_id,
        "idempotency_key": f"lease-job-{job_id}",
        "name": "lease-fencing",
        "resource": "gpu",
        "payload": {"template_id": "approved-gpu"},
        "created_at": datetime.now(timezone.utc).isoformat(),
    })
    attempt, created = create_execution_attempt(job_id, "kaggle", "lease-provider-key")
    assert created is True
    assert attempt["lease_expires_at"] is None

    first = claim_execution_attempt(attempt["id"], "dispatcher-a", lease_seconds=120)
    assert first["worker_id"] == "dispatcher-a"
    assert first["lease_expires_at"] is not None
    assert claim_execution_attempt(attempt["id"], "dispatcher-b") is None
    renewed = claim_execution_attempt(attempt["id"], "dispatcher-a", lease_seconds=180)
    assert renewed["worker_id"] == "dispatcher-a"


def test_expired_dispatcher_cannot_finalize_after_lease_is_taken_over(tmp_path, monkeypatch):
    from datetime import timedelta
    from sqlalchemy import update

    monkeypatch.setattr(settings, "database_url", None)
    monkeypatch.setattr(settings, "database_path", str(tmp_path / "attempt-fencing.sqlite3"))
    init_db()
    job_id = str(uuid4())
    create_job({
        "id": job_id,
        "idempotency_key": f"fencing-job-{job_id}",
        "name": "fencing",
        "resource": "gpu",
        "payload": {"template_id": "approved-gpu"},
        "created_at": datetime.now(timezone.utc).isoformat(),
    })
    attempt, _ = create_execution_attempt(job_id, "kaggle", "fencing-provider-key")
    claim_execution_attempt(attempt["id"], "dispatcher-old", lease_seconds=5)
    expired = (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()
    with connect() as conn:
        conn.execute(
            update(execution_attempts)
            .where(execution_attempts.c.id == attempt["id"])
            .values(lease_expires_at=expired)
        )
    new_owner = claim_execution_attempt(attempt["id"], "dispatcher-new", lease_seconds=120)
    assert new_owner["worker_id"] == "dispatcher-new"
    with pytest.raises(ValueError, match="lease was lost"):
        mark_execution_attempt_submitted(
            attempt["id"], "owner/kernel", worker_id="dispatcher-old"
        )
    with pytest.raises(ValueError, match="lease was lost"):
        finish_execution_attempt(
            attempt["id"], "unknown", error_message="late failure",
            worker_id="dispatcher-old",
        )
    accepted = mark_execution_attempt_submitted(
        attempt["id"], "owner/kernel", worker_id="dispatcher-new"
    )
    assert accepted["status"] == "submitted"
