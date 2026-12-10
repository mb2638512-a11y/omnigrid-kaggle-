import os
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from app.main import app
from app.config import settings

client = TestClient(app)


def test_health():
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"


def test_kaggle_status_is_honest_about_unverified_capabilities():
    response = client.get("/api/v1/kaggle/status")
    assert response.status_code == 200
    body = response.json()
    assert body["provider"] == "kaggle"
    assert body["capabilities"]["quota"] == "queryable_via_official_cli_not_checked"
    assert body["capabilities"]["interactive_session_start_stop"] == "not_exposed_by_verified_cli_contract"


def test_kaggle_capacity_reports_verified_weekly_24_7_coverage(monkeypatch):
    from datetime import datetime, timezone
    from app.providers.base import QuotaConfidence, QuotaSnapshot, ResourceKind
    from app.providers.kaggle import KaggleKernelProvider

    async def fake_quota(self, resource):
        total, used, remaining = (
            (30, 5, 25) if resource == ResourceKind.GPU else (9, 3, 6)
        )
        return QuotaSnapshot(
            provider="kaggle", account_ref="test-account", resource=resource,
            limit_hours=total, consumed_hours=used, available_hours=remaining,
            window_resets_at=datetime(2026, 12, 15, tzinfo=timezone.utc),
            observed_at=datetime.now(timezone.utc),
            confidence=QuotaConfidence.VERIFIED, source="test-official-quota",
        )

    monkeypatch.setattr(KaggleKernelProvider, "read_quota", fake_quota)
    response = client.get("/api/v1/kaggle/capacity")
    assert response.status_code == 200
    body = response.json()
    assert body["window_hours"] == 168
    cpu, gpu, tpu = body["resources"]
    assert cpu["resource"] == "cpu"
    assert cpu["quota_verified"] is True
    assert cpu["weekly_continuous_coverage_percent"] == pytest.approx(9 / 168 * 100)
    assert gpu["resource"] == "gpu"
    assert gpu["quota_verified"] is True
    assert gpu["weekly_continuous_coverage_percent"] == pytest.approx(30 / 168 * 100)
    assert gpu["equivalent_continuous_workers"] == pytest.approx(30 / 168)
    assert gpu["max_single_session_minutes"] == settings.kaggle_max_cpu_gpu_minutes
    assert tpu["resource"] == "tpu"
    assert tpu["weekly_continuous_coverage_percent"] == pytest.approx(9 / 168 * 100)
    assert tpu["max_single_session_minutes"] == settings.kaggle_max_tpu_minutes


def test_kaggle_status_exposes_guarded_auto_dispatch_configuration(monkeypatch):
    monkeypatch.setattr(settings, "kaggle_dispatch_enabled", True)
    monkeypatch.setattr(settings, "kaggle_auto_dispatch_enabled", True)
    monkeypatch.setattr(settings, "kaggle_gpu_template_id", "approved-gpu")
    monkeypatch.setattr(settings, "kaggle_gpu_accelerator", "NVIDIA Tesla T4")
    response = client.get("/api/v1/kaggle/status")
    assert response.status_code == 200
    body = response.json()
    assert body["auto_dispatch_enabled"] is True
    assert body["approved_templates_configured"]["gpu"] is True
    assert body["capabilities"]["automatic_scheduler"] == "enabled"


def test_kernel_reference_validation():
    response = client.get("/api/v1/kaggle/kernels/not-valid/status/extra")
    assert response.status_code in (404, 422)


def test_job_is_durably_queued_and_idempotent(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "database_url", None)
    monkeypatch.setattr(settings, "database_path", str(tmp_path / "jobs.sqlite3"))
    from app.db import init_db, outbox_events, connect, select
    init_db()
    payload = {"name": "nightly-evaluation", "resource": "gpu",
               "payload": {"artifact_uri": "s3://bucket/model"},
               "max_runtime_minutes": 90, "max_cost_usd": 2.5}
    headers = {"Idempotency-Key": "eval-run-0001"}
    first = client.post("/api/v1/jobs", json=payload, headers=headers)
    second = client.post("/api/v1/jobs", json=payload, headers=headers)
    assert first.status_code == 202
    assert second.status_code == 202
    assert first.json()["job"]["id"] == second.json()["job"]["id"]
    assert first.json()["job"]["state"] == "queued"
    assert first.json()["dispatch_enabled"] is False
    assert client.get("/api/v1/jobs").json()["queue"]["queued"] == 1
    with connect() as conn:
        events = conn.execute(select(outbox_events)).mappings().all()
    assert len(events) == 1
    assert events[0]["event_type"] == "job.accepted"


def test_job_idempotency_key_cannot_be_reused_for_different_job(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "database_url", None)
    monkeypatch.setattr(settings, "database_path", str(tmp_path / "jobs-conflict.sqlite3"))
    from app.db import init_db
    init_db()
    headers = {"Idempotency-Key": "same-key-0001"}
    a = client.post("/api/v1/jobs", json={"name":"first-job","resource":"cpu"}, headers=headers)
    b = client.post("/api/v1/jobs", json={"name":"other-job","resource":"gpu"}, headers=headers)
    assert a.status_code == 202
    assert b.status_code == 409


def test_queued_job_can_be_cancelled(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "database_url", None)
    monkeypatch.setattr(settings, "database_path", str(tmp_path / "jobs-cancel.sqlite3"))
    from app.db import init_db
    init_db()
    response = client.post("/api/v1/jobs", json={"name":"cancel-me","resource":"cpu"},
        headers={"Idempotency-Key":"cancel-key-0001"})
    job_id = response.json()["job"]["id"]
    cancelled = client.post(f"/api/v1/jobs/{job_id}/cancel")
    assert cancelled.status_code == 200
    assert cancelled.json()["job"]["state"] == "cancelled"


def test_queued_job_cannot_be_cancelled_after_dispatch_attempt_is_prepared(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "database_url", None)
    monkeypatch.setattr(settings, "database_path", str(tmp_path / "cancel-active-attempt.sqlite3"))
    from app.db import init_db, create_execution_attempt
    init_db()
    submitted = client.post(
        "/api/v1/jobs",
        json={"name": "dispatching-job", "resource": "gpu",
              "max_runtime_minutes": 30, "max_cost_usd": 0},
        headers={"Idempotency-Key": "dispatching-job-key-01"},
    )
    assert submitted.status_code == 202
    job_id = submitted.json()["job"]["id"]
    attempt, created = create_execution_attempt(
        job_id, "kaggle", "dispatching-job-provider-key"
    )
    assert created is True
    assert attempt["status"] == "prepared"

    cancelled = client.post(f"/api/v1/jobs/{job_id}/cancel")
    assert cancelled.status_code == 200
    assert cancelled.json()["cancelled"] is False
    assert cancelled.json()["job"]["state"] == "queued"


def test_attempt_artifact_download_is_scoped_and_streamed(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "database_url", None)
    monkeypatch.setattr(settings, "database_path", str(tmp_path / "artifact-download.sqlite3"))
    from app.db import init_db, create_execution_attempt, finish_execution_attempt
    from app import routes as api_routes

    class FakeArtifactStore:
        def download_uri(self, uri, destination):
            assert uri == "s3://omnigrid-artifacts/kaggle/test-owner/kernel/result.txt"
            destination.write_bytes(b"verified artifact bytes")
            return destination

    monkeypatch.setattr(api_routes, "S3ArtifactStore", FakeArtifactStore)
    init_db()
    submitted = client.post(
        "/api/v1/jobs",
        json={"name": "artifact-job", "resource": "gpu"},
        headers={"Idempotency-Key": "artifact-job-key-01"},
    )
    assert submitted.status_code == 202
    job_id = submitted.json()["job"]["id"]
    attempt, created = create_execution_attempt(
        job_id, "kaggle", "artifact-job-provider-key"
    )
    assert created is True
    finish_execution_attempt(
        attempt["id"], "succeeded",
        result={"artifacts": ["s3://omnigrid-artifacts/kaggle/test-owner/kernel/result.txt"]},
    )

    url = f"/api/v1/jobs/{job_id}/attempts/{attempt['id']}/artifacts/0"
    response = client.get(url)
    assert response.status_code == 200
    assert response.content == b"verified artifact bytes"
    assert "result.txt" in response.headers["content-disposition"]
    assert client.get(url.rsplit("/", 1)[0] + "/1").status_code == 404
    assert client.get(
        f"/api/v1/jobs/unknown-job/attempts/{attempt['id']}/artifacts/0"
    ).status_code == 404


def test_postgres_job_and_outbox_are_transactional(monkeypatch):
    database_url = os.getenv("OMNIGRID_OUTBOX_TEST_DATABASE_URL")
    if not database_url:
        pytest.skip("PostgreSQL integration URL is not configured")
    monkeypatch.setattr(settings, "database_url", database_url)
    from app.db import init_db, create_job, connect, outbox_events, select
    init_db()
    job_id = str(uuid4())
    job, created = create_job({
        "id": job_id, "idempotency_key": f"postgres-test-{job_id}",
        "name": "postgres-integration", "resource": "cpu",
        "payload": {"test": True}, "created_at": "2026-12-11T00:00:00+00:00",
    })
    assert created is True
    assert job["id"] == job_id
    with connect() as conn:
        events = conn.execute(
            select(outbox_events).where(outbox_events.c.aggregate_id == job_id)
        ).mappings().all()
    assert len(events) == 1


def test_scheduler_preview_never_claims_unknown_capacity(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "database_url", None)
    monkeypatch.setattr(settings, "database_path", str(tmp_path / "scheduler-preview.sqlite3"))
    from app.db import init_db
    init_db()
    submitted = client.post(
        "/api/v1/jobs",
        json={"name": "preview-job", "resource": "gpu", "max_runtime_minutes": 30, "max_cost_usd": 0},
        headers={"Idempotency-Key": "preview-job-key-01"},
    )
    assert submitted.status_code == 202
    preview = client.get("/api/v1/scheduler/preview")
    assert preview.status_code == 200
    body = preview.json()
    assert body["dispatch_enabled"] is False
    assert body["items"][0]["state"] == "blocked"
    assert body["items"][0]["reason"] == "no_verified_capacity"


def test_job_attempt_history_endpoint_is_read_only(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "database_url", None)
    monkeypatch.setattr(settings, "database_path", str(tmp_path / "attempt-history.sqlite3"))
    from app.db import init_db, create_execution_attempt
    init_db()
    response = client.post(
        "/api/v1/jobs",
        json={"name": "attempt-history", "resource": "cpu", "max_runtime_minutes": 10, "max_cost_usd": 0},
        headers={"Idempotency-Key": "attempt-history-key-01"},
    )
    assert response.status_code == 202
    job_id = response.json()["job"]["id"]
    attempt, created = create_execution_attempt(
        job_id, "test-provider", "attempt-history-provider-key"
    )
    assert created is True
    history = client.get(f"/api/v1/jobs/{job_id}/attempts")
    assert history.status_code == 200
    assert history.json()["items"][0]["id"] == attempt["id"]
    assert client.get("/api/v1/jobs/not-a-job/attempts").status_code == 404



def test_execution_attempt_dispatch_lease_fences_concurrent_operators(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "database_url", None)
    monkeypatch.setattr(settings, "database_path", str(tmp_path / "attempt-lease.sqlite3"))
    from app.db import (
        init_db, create_job, create_execution_attempt, claim_execution_attempt,
        mark_execution_attempt_submitted, finish_execution_attempt,
        execution_attempts, connect, update,
    )
    init_db()
    job, created = create_job({
        "id": str(uuid4()), "idempotency_key": "attempt-lease-job-001",
        "name": "lease-test", "resource": "gpu", "payload": {},
        "max_runtime_minutes": 30, "max_cost_usd": 0,
        "created_at": "2026-12-11T00:00:00+00:00",
    })
    assert created is True
    attempt, created = create_execution_attempt(
        job["id"], "kaggle", "attempt-lease-provider-key", worker_id="operator-a"
    )
    assert created is True
    assert claim_execution_attempt(attempt["id"], "operator-a") is not None
    assert claim_execution_attempt(attempt["id"], "operator-b") is None

    with connect() as conn:
        conn.execute(update(execution_attempts).where(
            execution_attempts.c.id == attempt["id"]
        ).values(lease_expires_at="2000-01-01T00:00:00+00:00"))
    reclaimed = claim_execution_attempt(attempt["id"], "operator-b")
    assert reclaimed is not None
    assert reclaimed["worker_id"] == "operator-b"

    # A dispatcher whose lease expired must not finalize or overwrite the new owner.
    with pytest.raises(ValueError, match="lease was lost"):
        mark_execution_attempt_submitted(
            attempt["id"], "test-owner/kernel-a", worker_id="operator-a"
        )
    with pytest.raises(ValueError, match="lease was lost"):
        finish_execution_attempt(
            attempt["id"], "unknown", error_message="stale result",
            worker_id="operator-a",
        )
    finished = finish_execution_attempt(
        attempt["id"], "unknown", error_message="reconciled by current owner",
        worker_id="operator-b",
    )
    assert finished["worker_id"] == "operator-b"
    assert finished["status"] == "unknown"


def test_kaggle_quota_endpoint_fails_closed_without_cli_data(monkeypatch):
    from app.providers.kaggle import KaggleKernelProvider
    from app.providers.base import QuotaConfidence, QuotaSnapshot, ResourceKind
    from datetime import datetime, timezone

    async def unknown_quota(self, resource):
        return QuotaSnapshot(
            provider="kaggle", account_ref="unverified", resource=resource,
            limit_hours=None, consumed_hours=None, available_hours=None,
            window_resets_at=None, observed_at=datetime.now(timezone.utc),
            confidence=QuotaConfidence.UNKNOWN, source="test-no-quota",
        )

    monkeypatch.setattr(KaggleKernelProvider, "read_quota", unknown_quota)
    response = client.get("/api/v1/kaggle/quota?resource=gpu")
    assert response.status_code == 200
    assert response.json()["verified"] is False
    assert response.json()["remaining_hours"] is None
