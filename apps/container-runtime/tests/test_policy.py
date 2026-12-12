import os
os.environ["OMNIGRID_RUNTIME_TOKEN"] = "test-secret"

from fastapi.testclient import TestClient
from app.main import app

client = TestClient(app)


def test_health_does_not_require_auth():
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json()["service"] == "container-runtime"


def test_runtime_requires_bearer_token():
    response = client.get("/v1/runtime")
    assert response.status_code == 401


def test_unknown_template_is_rejected_before_docker_access():
    response = client.post(
        "/v1/containers",
        headers={"Authorization": "Bearer test-secret"},
        json={"name": "demo-app", "template": "untrusted-image"},
    )
    assert response.status_code == 400


def test_invalid_name_is_rejected():
    response = client.post(
        "/v1/containers",
        headers={"Authorization": "Bearer test-secret"},
        json={"name": "../host", "template": "python"},
    )
    assert response.status_code == 422


def test_resource_limits_are_bounded():
    response = client.post(
        "/v1/containers",
        headers={"Authorization": "Bearer test-secret"},
        json={"name": "demo-app", "template": "python", "memory_mb": 8192},
    )
    assert response.status_code == 422
