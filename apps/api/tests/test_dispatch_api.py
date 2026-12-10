from datetime import datetime, timezone
from uuid import uuid4

from fastapi.testclient import TestClient

from app.config import settings
from app.db import create_job, init_db, list_execution_attempts, get_job
from app.kaggle_cli import cli
from app.main import app
from app.providers.base import ExecutionRef, QuotaConfidence, QuotaSnapshot, ResourceKind
from app.providers.kaggle import KaggleKernelProvider


def make_job(job_id, key):
    return create_job({
        "id": job_id,
        "idempotency_key": key,
        "name": "manual-kaggle-dispatch",
        "resource": "gpu",
        "payload": {"template_id": "approved-gpu"},
        "max_runtime_minutes": 30,
        "max_cost_usd": 0,
        "created_at": datetime.now(timezone.utc).isoformat(),
    })


def configure_dispatch(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "database_url", None)
    monkeypatch.setattr(settings, "database_path", str(tmp_path / "dispatch.sqlite3"))
    monkeypatch.setattr(settings, "kaggle_dispatch_enabled", True)
    monkeypatch.setattr(settings, "kaggle_kernel_template_root", str(tmp_path / "templates"))
    monkeypatch.setattr(settings, "kaggle_kernel_owner", "test-owner")
    monkeypatch.setattr(settings, "kaggle_gpu_accelerator", "NvidiaTeslaT4")
    monkeypatch.setattr(cli, "executable", "/usr/bin/kaggle")
    monkeypatch.setattr(cli, "configured", lambda: True)
    init_db()


def test_manual_dispatch_requires_verified_quota_and_marks_job_running(monkeypatch, tmp_path):
    configure_dispatch(monkeypatch, tmp_path)
    async def verified_quota(self, resource):
        return QuotaSnapshot(
            provider="kaggle", account_ref="test-account", resource=resource,
            limit_hours=10, consumed_hours=2, available_hours=8,
            window_resets_at=None, observed_at=datetime.now(timezone.utc),
            confidence=QuotaConfidence.VERIFIED, source="test",
        )
    async def submit(self, workload):
        assert workload.template_id == "approved-gpu"
        assert workload.max_runtime_minutes == 30
        return ExecutionRef("kaggle", "test-owner/omnigrid-test-kernel", datetime.now(timezone.utc))
    monkeypatch.setattr(KaggleKernelProvider, "read_quota", verified_quota)
    monkeypatch.setattr(KaggleKernelProvider, "validate_workload", lambda self, workload: True)
    monkeypatch.setattr(KaggleKernelProvider, "submit", submit)

    job_id = str(uuid4())
    make_job(job_id, f"dispatch-{job_id}")
    response = TestClient(app).post(f"/api/v1/jobs/{job_id}/dispatch")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["submitted"] is True
    assert body["attempt"]["status"] == "submitted"
    assert body["attempt"]["provider_execution_id"] == "test-owner/omnigrid-test-kernel"
    assert get_job(job_id)["state"] == "running"
    assert len(list_execution_attempts(job_id)) == 1


def test_manual_dispatch_stays_disabled_by_default(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "database_url", None)
    monkeypatch.setattr(settings, "database_path", str(tmp_path / "disabled-dispatch.sqlite3"))
    monkeypatch.setattr(settings, "kaggle_dispatch_enabled", False)
    init_db()
    job_id = str(uuid4())
    make_job(job_id, f"disabled-{job_id}")
    response = TestClient(app).post(f"/api/v1/jobs/{job_id}/dispatch")
    assert response.status_code == 503
    assert list_execution_attempts(job_id) == []


def test_manual_dispatch_refuses_unknown_quota(monkeypatch, tmp_path):
    configure_dispatch(monkeypatch, tmp_path)
    async def unknown_quota(self, resource):
        return QuotaSnapshot(
            provider="kaggle", account_ref="test-account", resource=resource,
            limit_hours=None, consumed_hours=None, available_hours=None,
            window_resets_at=None, observed_at=datetime.now(timezone.utc),
            confidence=QuotaConfidence.UNKNOWN, source="test-unknown",
        )
    monkeypatch.setattr(KaggleKernelProvider, "read_quota", unknown_quota)
    job_id = str(uuid4())
    make_job(job_id, f"unknown-quota-{job_id}")
    response = TestClient(app).post(f"/api/v1/jobs/{job_id}/dispatch")
    assert response.status_code == 409
    assert get_job(job_id)["state"] == "queued"
    assert list_execution_attempts(job_id) == []


def test_manual_dispatch_preflights_template_before_creating_attempt(monkeypatch, tmp_path):
    configure_dispatch(monkeypatch, tmp_path)
    async def verified_quota(self, resource):
        return QuotaSnapshot(
            provider="kaggle", account_ref="test-account", resource=resource,
            limit_hours=10, consumed_hours=2, available_hours=8,
            window_resets_at=None, observed_at=datetime.now(timezone.utc),
            confidence=QuotaConfidence.VERIFIED, source="test",
        )
    monkeypatch.setattr(KaggleKernelProvider, "read_quota", verified_quota)
    job_id = str(uuid4())
    make_job(job_id, f"preflight-{job_id}")
    response = TestClient(app).post(f"/api/v1/jobs/{job_id}/dispatch")
    assert response.status_code == 409
    assert "preflight failed" in response.json()["detail"].lower()
    assert list_execution_attempts(job_id) == []
