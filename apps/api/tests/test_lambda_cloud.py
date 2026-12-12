import json

import httpx
import pytest

from app.providers.base import ResourceKind, WorkloadRequest
from app.providers.lambda_cloud import LambdaCloudProvider


def lambda_types():
    return {"data": {
        "gpu_1x_a10": {
            "instance_type": {
                "name": "gpu_1x_a10", "description": "1x A10",
                "gpu_description": "NVIDIA A10", "price_cents_per_hour": 200,
                "specs": {"vcpus": 16, "memory_gib": 64, "storage_gib": 500, "gpus": 1},
                "architecture": "x86_64",
            },
            "regions_with_capacity_available": [{"name": "us-west-1", "description": "California"}],
        }
    }}


@pytest.mark.asyncio
async def test_lambda_cloud_discovery_launch_restart_terminate_and_secret_redaction():
    calls = []

    def handler(request):
        calls.append((request.method, request.url.path, request.content))
        if request.method == "GET" and request.url.path == "/instance-types":
            return httpx.Response(200, json=lambda_types())
        if request.method == "GET" and request.url.path == "/ssh-keys":
            return httpx.Response(200, json={"data": [{"name": "my-ssh-key"}]})
        if request.method == "POST" and request.url.path == "/instance-operations/launch":
            body = json.loads(request.content)
            assert body["ssh_key_names"] == ["my-ssh-key"]
            return httpx.Response(200, json={"data": {"instance_ids": ["instance-1"]}})
        if request.method == "GET" and request.url.path == "/instances/instance-1":
            return httpx.Response(200, json={"data": {
                "id": "instance-1", "status": "active",
                "jupyter_token": "secret-token",
                "jupyter_url": "https://jupyter.example/?token=secret-token",
                "region": {"name": "us-west-1"},
                "actions": {"restart": {"available": True}, "terminate": {"available": True}},
            }})
        if request.method == "POST" and request.url.path.endswith("/restart"):
            return httpx.Response(200, json={"data": {"restarted_instances": []}})
        if request.method == "POST" and request.url.path.endswith("/terminate"):
            return httpx.Response(200, json={"data": {"terminated_instances": []}})
        return httpx.Response(200, json={"data": {}})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler),
                               base_url="https://cloud.lambda.com/api/v1")
    provider = LambdaCloudProvider("lambda-api-key", client=client)
    offers = await provider.discover_capacity()
    assert offers[0].accelerator == "NVIDIA A10"
    assert offers[0].cost_per_hour_usd == 2.0
    request = WorkloadRequest(
        job_id="lambda-training-1", resource=ResourceKind.GPU, max_runtime_minutes=60,
        max_cost_usd=3.0,
        payload={
            "paid_compute_approved": True, "instance_type_name": "gpu_1x_a10",
            "region_name": "us-west-1", "ssh_key_names": ["my-ssh-key"],
            "name": "omnigrid-training",
        },
    )
    ref = await provider.submit(request)
    assert ref.execution_id == "instance-1"
    assert ref.metadata["estimated_compute_cost_usd"] == 2.0
    status = await provider.get_status("instance-1")
    assert status.state == "active"
    safe_instance = await provider.get_instance("instance-1")
    assert "jupyter_token" not in safe_instance["data"]
    assert "token=" not in safe_instance["data"]["jupyter_url"]
    access = await provider.get_jupyter_access("instance-1")
    assert access["jupyter_token"] == "secret-token"
    await provider.restart_instance("instance-1", paid_compute_approved=True,
                                    estimated_total_usd=0.5, max_cost_usd=1.0)
    await provider.terminate_instance("instance-1", confirmed=True)
    await client.aclose()


@pytest.mark.asyncio
async def test_lambda_cloud_capacity_and_quota_errors_are_not_faked():
    def handler(request):
        if request.url.path == "/instance-types":
            return httpx.Response(200, json={"data": {
                "gpu_1x_a10": {
                    "instance_type": {"price_cents_per_hour": 200, "specs": {"vcpus": 16, "memory_gib": 64, "gpus": 1}},
                    "regions_with_capacity_available": [],
                }
            }})
        return httpx.Response(400, json={"error": {"code": "global/quota-exceeded"}})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler),
                               base_url="https://cloud.lambda.com/api/v1")
    provider = LambdaCloudProvider("token", client=client)
    assert await provider.discover_capacity() == []
    quota = await provider.read_quota(ResourceKind.GPU)
    assert quota.confidence.value == "unknown"
    request = WorkloadRequest(
        job_id="lambda-no-capacity", resource=ResourceKind.GPU, max_runtime_minutes=30,
        max_cost_usd=5.0,
        payload={"paid_compute_approved": True, "instance_type_name": "gpu_1x_a10",
                 "region_name": "us-east-1", "ssh_key_names": ["key"]},
    )
    with pytest.raises(RuntimeError):
        await provider.submit(request)
    await client.aclose()


@pytest.mark.asyncio
async def test_lambda_filesystem_create_delete_requires_confirmation():
    def handler(request):
        if request.method == "POST" and request.url.path == "/filesystems":
            return httpx.Response(200, json={"data": {"id": "fs-1", "name": "models"}})
        return httpx.Response(200, json={"data": {"deleted_ids": ["fs-1"]}})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler),
                               base_url="https://cloud.lambda.com/api/v1")
    provider = LambdaCloudProvider("token", client=client)
    created = await provider.create_filesystem("models", "us-west-1",
        paid_compute_approved=True, estimated_total_usd=1.0, max_cost_usd=2.0)
    assert created["data"]["id"] == "fs-1"
    with pytest.raises(PermissionError):
        await provider.delete_filesystem("fs-1")
    await provider.delete_filesystem("fs-1", confirmed=True)
    await client.aclose()
