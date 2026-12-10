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
    assert body["capabilities"]["quota"] == "not_verified"
    assert body["capabilities"]["interactive_session_start_stop"] == "not_exposed_by_verified_cli_contract"


def test_kernel_reference_validation():
    response = client.get("/api/v1/kaggle/kernels/not-valid/status/extra")
    assert response.status_code in (404, 422)


def test_job_is_durably_queued_and_idempotent(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "database_path", str(tmp_path / "jobs.sqlite3"))
    from app.db import init_db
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


def test_job_idempotency_key_cannot_be_reused_for_different_job(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "database_path", str(tmp_path / "jobs-conflict.sqlite3"))
    from app.db import init_db
    init_db()
    headers = {"Idempotency-Key": "same-key-0001"}
    a = client.post("/api/v1/jobs", json={"name":"first-job","resource":"cpu"}, headers=headers)
    b = client.post("/api/v1/jobs", json={"name":"other-job","resource":"gpu"}, headers=headers)
    assert a.status_code == 202
    assert b.status_code == 409


def test_queued_job_can_be_cancelled(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "database_path", str(tmp_path / "jobs-cancel.sqlite3"))
    from app.db import init_db
    init_db()
    response = client.post("/api/v1/jobs", json={"name":"cancel-me","resource":"cpu"},
        headers={"Idempotency-Key":"cancel-key-0001"})
    job_id = response.json()["job"]["id"]
    cancelled = client.post(f"/api/v1/jobs/{job_id}/cancel")
    assert cancelled.status_code == 200
    assert cancelled.json()["job"]["state"] == "cancelled"
