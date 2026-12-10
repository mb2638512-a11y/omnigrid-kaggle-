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
    assert body["capabilities"]["quota"] == "not_verified"
    assert body["capabilities"]["interactive_session_start_stop"] == "not_exposed_by_verified_cli_contract"

def test_kernel_reference_validation():
    response = client.get("/api/v1/kaggle/kernels/not-valid/status/extra")
    assert response.status_code in (404, 422)
