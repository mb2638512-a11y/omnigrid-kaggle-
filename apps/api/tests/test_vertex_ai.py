import json

import httpx
import pytest

from app.providers.base import ResourceKind, WorkloadRequest




@pytest.mark.asyncio
async def test_vertex_ai_custom_job_create_cancel_and_quota_limits():
    from app.providers.vertex_ai import VertexAIProvider

    calls = []

    def ai_handler(request):
        calls.append((request.method, request.url.path, request.url.params, request.content))
        if request.method == "POST":
            return httpx.Response(200, json={
                "name": "projects/proj-1/locations/us-central1/customJobs/job-1",
                "state": "JOB_STATE_PENDING",
            })
        return httpx.Response(200, json={
            "name": "projects/proj-1/locations/us-central1/customJobs/job-1",
            "state": "JOB_STATE_RUNNING",
            "webAccessUris": {"workerpool0-0": "https://shell.example"},
            "jobSpec": {"baseOutputDirectory": {"outputUriPrefix": "gs://bucket/output/"}},
        })

    def compute_handler(request):
        return httpx.Response(200, json={"quotas": [{"metric": "NVIDIA_T4_GPUS", "limit": 8, "usage": 2}]})

    def quota_handler(request):
        return httpx.Response(200, json={"metrics": [{
            "metric": "aiplatform.googleapis.com/custom_model_training_nvidia_t4_gpus",
            "consumerQuotaLimits": [{"quotaBuckets": [{"effectiveLimit": "8"}]}],
        }]})

    client = httpx.AsyncClient(transport=httpx.MockTransport(ai_handler),
                               base_url="https://us-central1-aiplatform.googleapis.com")
    compute_client = httpx.AsyncClient(transport=httpx.MockTransport(compute_handler),
                                       base_url="https://compute.googleapis.com")
    quota_client = httpx.AsyncClient(transport=httpx.MockTransport(quota_handler),
                                     base_url="https://serviceusage.googleapis.com")
    provider = VertexAIProvider("google-token", "proj-1", "us-central1",
                                client=client, compute_client=compute_client,
                                quota_client=quota_client)
    request = WorkloadRequest(
        job_id="gpu-training-1", resource=ResourceKind.GPU, max_runtime_minutes=120,
        max_cost_usd=8.0,
        payload={
            "paid_compute_approved": True, "estimated_total_usd": 4.5,
            "job_body": {
                "displayName": "OMNIGRID GPU training",
                "jobSpec": {"workerPoolSpecs": [{
                    "machineSpec": {"machineType": "n1-standard-8",
                                    "acceleratorType": "NVIDIA_TESLA_T4", "acceleratorCount": 1},
                    "replicaCount": "1",
                    "containerSpec": {"imageUri": "us-docker.pkg.dev/project/image:latest",
                                      "command": ["python", "train.py"]},
                }]},
            },
        },
    )
    ref = await provider.submit(request)
    assert ref.execution_id.endswith("/customJobs/job-1")
    body = json.loads(next(call[3] for call in calls if call[0] == "POST" and "customJobs" in call[1]))
    assert body["jobSpec"]["scheduling"]["timeout"] == "7200s"
    assert (await provider.get_status(ref.execution_id)).state == "job_state_running"
    assert await provider.cancel(ref.execution_id) is True
    limits = await provider.get_vertex_quota_limits()
    assert limits["metrics"][0]["metric"].endswith("nvidia_t4_gpus")
    assert (await provider.collect_outputs(ref.execution_id))["outputUriPrefix"] == "gs://bucket/output/"
    await client.aclose()
    await compute_client.aclose()
    await quota_client.aclose()


@pytest.mark.asyncio
async def test_vertex_ai_requires_spend_approval_and_delete_confirmation():
    from app.providers.vertex_ai import VertexAIProvider

    client = httpx.AsyncClient(transport=httpx.MockTransport(
        lambda request: httpx.Response(200, json={})
    ), base_url="https://us-central1-aiplatform.googleapis.com")
    compute_client = httpx.AsyncClient(transport=httpx.MockTransport(
        lambda request: httpx.Response(200, json={})
    ), base_url="https://compute.googleapis.com")
    quota_client = httpx.AsyncClient(transport=httpx.MockTransport(
        lambda request: httpx.Response(200, json={})
    ), base_url="https://serviceusage.googleapis.com")
    provider = VertexAIProvider("token", "project", "us-central1",
                                client=client, compute_client=compute_client,
                                quota_client=quota_client)
    request = WorkloadRequest(
        job_id="gpu-training-2", resource=ResourceKind.GPU, max_runtime_minutes=60,
        max_cost_usd=1.0, payload={"job_body": {"displayName": "test", "jobSpec": {"workerPoolSpecs": [{}]}}},
    )
    with pytest.raises(PermissionError):
        await provider.submit(request)
    with pytest.raises(PermissionError):
        await provider.delete_job("projects/project/locations/us-central1/customJobs/job-2")
    await client.aclose()
    await compute_client.aclose()
    await quota_client.aclose()
