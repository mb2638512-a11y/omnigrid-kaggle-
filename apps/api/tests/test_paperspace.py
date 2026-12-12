import json

import httpx
import pytest

from app.providers.base import ResourceKind, WorkloadRequest
from app.providers.paperspace import PaperspaceProvider


@pytest.mark.asyncio
async def test_paperspace_machine_lifecycle_and_availability():
    calls = []

    def handler(request):
        calls.append((request.method, request.url.path, request.content))
        if request.method == "POST" and request.url.path == "/machines":
            body = json.loads(request.content)
            return httpx.Response(200, json={
                "data": {"id": "machine-1", "state": "starting",
                         "usageRate": 2.4, "storageRate": 0.2},
                "event": {"id": "event-1", "state": "new"},
            })
        if request.url.path == "/machine-availability":
            return httpx.Response(200, json={"available": True})
        if request.url.path == "/machines/machine-1":
            return httpx.Response(200, json={"id": "machine-1", "state": "ready",
                                             "usageRate": 2.4, "storageRate": 0.2})
        if request.url.path == "/machine-events":
            return httpx.Response(200, json={"items": [{"id": "event-1", "state": "done"}],
                                             "hasMore": False})
        return httpx.Response(200, json={})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler),
                               base_url="https://api.paperspace.com/v1")
    provider = PaperspaceProvider("paperspace-token", client=client)
    request = WorkloadRequest(
        job_id="ps-gpu-1", resource=ResourceKind.GPU, max_runtime_minutes=90,
        max_cost_usd=5.0,
        payload={
            "paid_compute_approved": True, "estimated_total_usd": 3.2,
            "machine_body": {
                "machineType": "A100", "name": "omnigrid-a100",
                "region": "ny2", "templateId": "template-1", "diskSize": 100,
            },
        },
    )
    ref = await provider.submit(request)
    assert ref.execution_id == "machine-1"
    body = json.loads(next(call[2] for call in calls if call[0] == "POST" and call[1] == "/machines"))
    assert body["autoShutdownEnabled"] is True
    assert body["autoShutdownTimeout"] == 1.5
    assert body["startOnCreate"] is True
    assert (await provider.get_status(ref.execution_id)).state == "ready"
    assert (await provider.get_machine_availability("A100", "ny2"))["available"] is True
    assert (await provider.get_events(ref.execution_id))["items"][0]["id"] == "event-1"
    await provider.stop_machine(ref.execution_id)
    await client.aclose()


@pytest.mark.asyncio
async def test_paperspace_paid_actions_require_approval_and_delete_confirmation():
    client = httpx.AsyncClient(transport=httpx.MockTransport(
        lambda request: httpx.Response(200, json={})
    ), base_url="https://api.paperspace.com/v1")
    provider = PaperspaceProvider("token", client=client)
    with pytest.raises(PermissionError):
        await provider.start_machine("machine-2")
    with pytest.raises(PermissionError):
        await provider.delete_machine("machine-2")
    await provider.start_machine("machine-2", paid_compute_approved=True,
                                 estimated_total_usd=0.5, max_cost_usd=1.0)
    await client.aclose()
