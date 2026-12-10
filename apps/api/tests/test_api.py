from fastapi.testclient import TestClient
from app.main import app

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

def test_kernel_reference_validation():
    response = client.get("/api/v1/kaggle/kernels/not-valid/status/extra")
    assert response.status_code in (404, 422)


def test_production_api_requires_bearer_token(monkeypatch):
    from app.config import settings
    monkeypatch.setattr(settings, "environment", "production")
    monkeypatch.setattr(settings, "api_access_token", "test-only-secret")
    denied = client.get("/api/v1/kaggle/status")
    assert denied.status_code == 401
    allowed = client.get("/api/v1/kaggle/status",
        headers={"Authorization": "Bearer test-only-secret"})
    assert allowed.status_code == 200


def test_production_api_fails_closed_without_configured_token(monkeypatch):
    from app.config import settings
    monkeypatch.setattr(settings, "environment", "production")
    monkeypatch.setattr(settings, "api_access_token", None)
    response = client.get("/api/v1/kaggle/status",
        headers={"Authorization": "Bearer anything"})
    assert response.status_code == 503


def test_job_attempt_history_is_read_only_and_job_scoped():
    # This test must not depend on another test having initialized the database.
    from app.db import init_db
    init_db()
    response = client.get("/api/v1/jobs/not-a-real-job/attempts")
    assert response.status_code == 404
