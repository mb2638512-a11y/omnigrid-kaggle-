import os
import pytest
from fastapi.testclient import TestClient

pytestmark = pytest.mark.skipif(
    os.getenv("OMNIGRID_RUN_DOCKER_INTEGRATION") != "1",
    reason="set OMNIGRID_RUN_DOCKER_INTEGRATION=1 to use a real Docker Engine",
)

TOKEN = os.getenv("OMNIGRID_RUNTIME_TOKEN", "integration-test-token")
os.environ.setdefault("OMNIGRID_RUNTIME_TOKEN", TOKEN)

from app import main

client = TestClient(main.app)
headers = {"Authorization": f"Bearer {TOKEN}"}


def test_real_engine_create_list_logs_stop_restart_delete():
    engine = main.docker_client()
    network_created = False
    try:
        try:
            engine.networks.get(main.RUNTIME_NETWORK)
        except Exception:
            engine.networks.create(main.RUNTIME_NETWORK, driver="bridge")
            network_created = True

        runtime = client.get("/v1/runtime", headers=headers)
        assert runtime.status_code == 200
        assert runtime.json()["connected"] is True

        created = client.post(
            "/v1/containers",
            headers=headers,
            json={"name": "ci-smoke", "template": "python"},
        )
        assert created.status_code == 201, created.text
        container_id = created.json()["id"]

        listed = client.get("/v1/containers", headers=headers)
        assert any(item["id"] == container_id for item in listed.json()["items"])

        logs = client.get(f"/v1/containers/{container_id}/logs", headers=headers)
        assert logs.status_code == 200

        stopped = client.post(f"/v1/containers/{container_id}/stop", headers=headers)
        assert stopped.status_code == 200
        restarted = client.post(f"/v1/containers/{container_id}/restart", headers=headers)
        assert restarted.status_code == 200
        assert restarted.json()["status"] == "running"

        client.post(f"/v1/containers/{container_id}/stop", headers=headers)
        deleted = client.delete(f"/v1/containers/{container_id}", headers=headers)
        assert deleted.status_code == 200
        assert deleted.json()["deleted"] is True
    finally:
        try:
            for container in engine.containers.list(all=True, filters={"name": "og-ci-smoke"}):
                container.remove(force=True)
        except Exception:
            pass
        if network_created:
            try:
                engine.networks.get(main.RUNTIME_NETWORK).remove()
            except Exception:
                pass
