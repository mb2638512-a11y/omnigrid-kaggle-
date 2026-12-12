import json
from datetime import datetime, timezone
from types import SimpleNamespace

import httpx
import pytest

from app.providers.base import ResourceKind, WorkloadRequest
from app.providers.huggingface import HuggingFaceJobsProvider
from app.providers.runpod import RunPodProvider
from app.providers.vast_ai import VastAIProvider
from app.providers.colab_mcp import ColabMCPProvider


class FakeHFSDK:
    def __init__(self):
        self.last_run = None

    def run_job(self, **kwargs):
        self.last_run = kwargs
        return SimpleNamespace(id="hf-job-123", url="https://huggingface.co/jobs/test/123")

    def list_jobs_hardware(self, **kwargs):
        return [{"name": "a10g-small", "cpu": "4 vCPU", "ram": "15 GB", "accelerator": {"model": "A10G"}, "availability": "available", "unit_cost_usd": 0.0167, "unit_label": "minute"}]

    def inspect_job(self, **kwargs):
        return SimpleNamespace(status=SimpleNamespace(stage="RUNNING", message="ok"))

    def fetch_job_logs(self, **kwargs):
        return iter(["line one", "line two"])

    def fetch_job_metrics(self, **kwargs):
        return iter([{"cpu_usage_pct": 10}])

    def cancel_job(self, **kwargs):
        return True

    def rerun_job(self, **kwargs):
        return SimpleNamespace(id="hf-job-456", url="https://huggingface.co/jobs/test/456")

    def create_scheduled_job(self, **kwargs):
        self.scheduled_kwargs = kwargs
        return SimpleNamespace(id="hf-scheduled-1", url="https://huggingface.co/jobs/scheduled/1")

    def inspect_scheduled_job(self, **kwargs):
        return {"id": kwargs["scheduled_job_id"], "suspend": False}

    def suspend_scheduled_job(self, **kwargs):
        return True

    def resume_scheduled_job(self, **kwargs):
        return True

    def delete_scheduled_job(self, **kwargs):
        return True

    def trigger_scheduled_job(self, **kwargs):
        return SimpleNamespace(id="hf-job-triggered")


@pytest.mark.asyncio
async def test_huggingface_paid_job_requires_explicit_approval():
    provider = HuggingFaceJobsProvider("hf-test-token", sdk=FakeHFSDK())
    request = WorkloadRequest(
        job_id="job-1", resource=ResourceKind.GPU, max_runtime_minutes=30,
        max_cost_usd=2.0, payload={"image": "python:3.12", "command": ["python", "-c", "print(1)"]},
    )
    with pytest.raises(PermissionError):
        await provider.submit(request)


@pytest.mark.asyncio
async def test_huggingface_job_native_controls_and_lifecycle():
    sdk = FakeHFSDK()
    provider = HuggingFaceJobsProvider("hf-test-token", namespace="my-org", sdk=sdk)
    request = WorkloadRequest(
        job_id="job-1", resource=ResourceKind.GPU, max_runtime_minutes=60,
        max_cost_usd=3.0,
        payload={
            "paid_compute_approved": True, "image": "python:3.12",
            "command": ["python", "-c", "print(1)"], "flavor": "a10g-small",
            "attempts": 2, "ssh": True,
        },
    )
    ref = await provider.submit(request)
    assert ref.execution_id == "hf-job-123"
    assert sdk.last_run["timeout"] == 3600
    assert sdk.last_run["namespace"] == "my-org"
    assert sdk.last_run["ssh"] is True
    offers = await provider.discover_capacity()
    assert offers[0].cpu_cores == 4
    assert offers[0].memory_gib == 15
    assert offers[0].cost_per_hour_usd == pytest.approx(1.002)
    assert (await provider.get_status(ref.execution_id)).state == "running"
    assert "line one" in await provider.get_logs(ref.execution_id)
    assert await provider.cancel(ref.execution_id) is True


@pytest.mark.asyncio
async def test_runpod_pod_controls_use_documented_routes_and_confirm_delete():
    seen = []

    def handler(request):
        seen.append((request.method, request.url.path))
        if request.method == "GET":
            return httpx.Response(200, json={"id": "pod-1", "desiredStatus": "RUNNING"})
        return httpx.Response(200, json={"ok": True})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="https://rest.runpod.io/v1")
    provider = RunPodProvider("rp-test", client=client)
    await provider.get_pod("pod-1", includeMachine=True)
    await provider.stop_pod("pod-1")
    with pytest.raises(PermissionError):
        await provider.delete_pod("pod-1")
    await provider.delete_pod("pod-1", confirmed=True)
    assert ("GET", "/pods/pod-1") in seen
    assert ("POST", "/pods/pod-1/stop") in seen
    assert ("DELETE", "/pods/pod-1") in seen
    await client.aclose()


@pytest.mark.asyncio
async def test_vast_offer_search_uses_bearer_auth_and_encoded_query():
    def handler(request):
        assert request.headers["Authorization"] == "Bearer vast-test"
        assert request.url.path == "/api/v0/bundles/"
        assert "gpu_name" in request.url.params["q"]
        return httpx.Response(200, json={"offers": [{"id": 9, "gpu_name": "H100"}]})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="https://cloud.vast.ai",
                               headers={"Authorization": "Bearer vast-test"})
    provider = VastAIProvider("vast-test", client=client)
    result = await provider.search_offers({"gpu_name": "H100"})
    assert result["offers"][0]["id"] == 9
    await client.aclose()


@pytest.mark.asyncio
async def test_colab_session_uses_parent_and_session_id_not_request_id():
    calls = []

    def handler(request):
        body = json.loads(request.content)
        calls.append(body)
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": body["id"],
                                         "result": {"structuredContent": {"name": "runtimes/rt1/sessions/s1"}}})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    provider = ColabMCPProvider("google-oauth-test", client=client)
    await provider.create_session("runtimes/rt1", "session-one")
    args = calls[0]["params"]["arguments"]
    assert args == {"parent": "runtimes/rt1", "sessionId": "session-one"}
    await client.aclose()



@pytest.mark.asyncio
async def test_runpod_compute_start_requires_approved_budget():
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(200, json={"ok": True})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="https://rest.runpod.io/v1")
    provider = RunPodProvider("rp-test", client=client)
    with pytest.raises(PermissionError):
        await provider.start_pod("pod-1")
    await provider.start_pod("pod-1", paid_compute_approved=True,
                             estimated_total_usd=0.50, max_cost_usd=1.00)
    assert len(calls) == 1
    assert calls[0].url.path == "/pods/pod-1/start"
    await client.aclose()


def test_colab_runtime_file_path_blocks_traversal():
    with pytest.raises(ValueError):
        ColabMCPProvider._safe_runtime_path("../../etc/passwd")
    assert ColabMCPProvider._safe_runtime_path("content/model.bin") == "content/model.bin"


@pytest.mark.asyncio
async def test_vast_instance_update_requires_budget_approval():
    client = httpx.AsyncClient(transport=httpx.MockTransport(
        lambda request: httpx.Response(200, json={"ok": True})
    ), base_url="https://cloud.vast.ai")
    provider = VastAIProvider("vast-test", client=client)
    with pytest.raises(PermissionError):
        await provider.update_instance("inst-1", {"label": "changed"})
    await client.aclose()



@pytest.mark.asyncio
async def test_vast_start_stop_use_official_sdk_controls():
    class FakeVastSDK:
        def __init__(self):
            self.calls = []

        def start_instance(self, id):
            self.calls.append(("start", id))
            return {"success": True}

        def stop_instance(self, id):
            self.calls.append(("stop", id))
            return {"success": True}

    sdk = FakeVastSDK()
    client = httpx.AsyncClient(transport=httpx.MockTransport(
        lambda request: httpx.Response(200, json={})
    ), base_url="https://cloud.vast.ai")
    provider = VastAIProvider("vast-test", client=client, sdk=sdk)
    with pytest.raises(PermissionError):
        await provider.start_instance("123")
    await provider.start_instance("123", paid_compute_approved=True,
                                  estimated_total_usd=0.5, max_cost_usd=1.0)
    await provider.stop_instance("123")
    assert sdk.calls == [("start", 123), ("stop", 123)]
    await client.aclose()


@pytest.mark.asyncio
async def test_vast_discover_offers_normalizes_price_and_vram():
    def handler(request):
        return httpx.Response(200, json={"offers": [{
            "id": 12, "num_gpus": 1, "gpu_name": "RTX 4090",
            "gpu_ram": 24576, "cpu_cores": 16, "cpu_ram": 64,
            "dph_total": 0.42, "rentable": True, "reliability": 0.99,
            "geolocation": "US",
        }]})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="https://cloud.vast.ai")
    provider = VastAIProvider("vast-test", client=client)
    offers = await provider.discover_offers({"rentable": {"eq": True}})
    assert offers[0].accelerator == "RTX 4090"
    assert offers[0].accelerator_memory_gib == pytest.approx(24)
    assert offers[0].cost_per_hour_usd == pytest.approx(0.42)
    await client.aclose()



@pytest.mark.asyncio
async def test_runpod_network_volume_creation_and_delete_safety():
    calls = []

    def handler(request):
        calls.append((request.method, request.url.path, request.content))
        return httpx.Response(200, json={"id": "vol-1"})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="https://rest.runpod.io/v1")
    provider = RunPodProvider("rp-test", client=client)
    with pytest.raises(PermissionError):
        await provider.create_network_volume({"name": "checkpoints", "size": 100, "dataCenterId": "EU-RO-1"})
    await provider.create_network_volume(
        {"name": "checkpoints", "size": 100, "dataCenterId": "EU-RO-1"},
        paid_compute_approved=True, estimated_total_usd=1.0, max_cost_usd=2.0,
    )
    with pytest.raises(PermissionError):
        await provider.delete_network_volume("vol-1")
    await provider.delete_network_volume("vol-1", confirmed=True)
    assert calls[0][0:2] == ("POST", "/networkvolumes")
    assert calls[1][0:2] == ("DELETE", "/networkvolumes/vol-1")
    await client.aclose()


@pytest.mark.asyncio
async def test_runpod_billing_filters_are_allowlisted():
    client = httpx.AsyncClient(transport=httpx.MockTransport(
        lambda request: httpx.Response(200, json={"records": []})
    ), base_url="https://rest.runpod.io/v1")
    provider = RunPodProvider("rp-test", client=client)
    with pytest.raises(ValueError):
        await provider.get_pod_billing(secret="not-allowed")
    result = await provider.get_pod_billing(bucketSize="day", grouping="gpuTypeId")
    assert result == {"records": []}
    await client.aclose()



@pytest.mark.asyncio
async def test_huggingface_scheduled_job_requires_monthly_budget():
    sdk = FakeHFSDK()
    provider = HuggingFaceJobsProvider("hf-test-token", sdk=sdk)
    request = WorkloadRequest(
        job_id="scheduled-1", resource=ResourceKind.GPU, max_runtime_minutes=60,
        max_cost_usd=10.0,
        payload={
            "paid_compute_approved": True, "schedule": "@hourly",
            "max_runs_per_month": 10, "estimated_run_cost_usd": 0.50,
            "image": "python:3.12", "command": ["python", "train.py"],
            "flavor": "a10g-small", "suspend": True,
        },
    )
    result = await provider.create_scheduled_job(request)
    assert result["scheduled_job_id"] == "hf-scheduled-1"
    assert result["monthly_budget_usd"] == 10.0
    assert sdk.scheduled_kwargs["timeout"] == 3600
    with pytest.raises(ValueError):
        provider._require_recurring_budget(True, 2.0, 10, 10.0)



@pytest.mark.asyncio
async def test_colab_runtime_creation_checks_eligibility_and_uses_stable_request_id():
    calls = []
    runtime_spec = {"variant": "VARIANT_GPU", "accelerator": "T4", "shape": "SHAPE_STANDARD"}

    def handler(request):
        body = request.json()
        calls.append(body)
        tool = body["params"]["name"]
        if tool == "list_runtime_specs":
            data = {"runtimeSpecs": [{"key": runtime_spec, "eligible": True}]}
        else:
            data = {"name": "runtimes/rt-123", "runtimeSpec": runtime_spec}
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": body["id"],
                                         "result": {"structuredContent": data}})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    provider = ColabMCPProvider("google-oauth-test", client=client)
    first = await provider.create_runtime(runtime_spec, request_id="omnigrid-job-1")
    second = await provider.create_runtime(runtime_spec, request_id="omnigrid-job-1")
    assert first["name"] == "runtimes/rt-123"
    create_ids = [call["params"]["arguments"]["requestId"] for call in calls
                  if call["params"]["name"] == "create_runtime"]
    assert len(create_ids) == 2 and create_ids[0] == create_ids[1]
    await client.aclose()



class FakeModalClient:
    def __init__(self):
        self.closed = False

    def close(self):
        self.closed = True


class FakeModalSandbox:
    last_create = None

    def __init__(self, object_id="sb-modal-1"):
        self.object_id = object_id
        self.terminated = False
        self.logs = SimpleNamespace(tail=lambda entries=100: [SimpleNamespace(message="modal log\n")])

    @classmethod
    def create(cls, *args, **kwargs):
        cls.last_create = (args, kwargs)
        return cls()

    @classmethod
    def from_id(cls, sandbox_id, client=None):
        return cls(object_id=sandbox_id)

    def poll(self):
        return None

    def terminate(self, wait=False):
        self.terminated = True
        return 0


class FakeModalSDK:
    class Client:
        @staticmethod
        def from_credentials(token_id, token_secret):
            assert token_id == "modal-token-id"
            assert token_secret == "modal-token-secret"
            return FakeModalClient()

    class App:
        @staticmethod
        def lookup(name, client=None, create_if_missing=False):
            return SimpleNamespace(name=name)

    class Image:
        @staticmethod
        def from_registry(name, secret=None):
            return SimpleNamespace(name=name, secret=secret)

    class Secret:
        @staticmethod
        def from_name(name, client=None):
            return SimpleNamespace(name=name)

    class Volume:
        @staticmethod
        def from_name(name, client=None):
            return SimpleNamespace(name=name)

    Sandbox = FakeModalSandbox


@pytest.mark.asyncio
async def test_modal_sandbox_submit_uses_native_resources_and_budget_gate():
    from app.providers.modal import ModalSandboxProvider

    provider = ModalSandboxProvider("modal-token-id", "modal-token-secret", sdk=FakeModalSDK)
    request = WorkloadRequest(
        job_id="model-train-1", resource=ResourceKind.GPU, max_runtime_minutes=30,
        max_cost_usd=2.0,
        payload={
            "paid_compute_approved": True, "estimated_total_usd": 0.75,
            "command": ["python", "-c", "print('hello')"], "image": "python:3.12-slim",
            "gpu": "A10G", "cpu": 4, "memory_mib": 8192, "runtime": "vm",
            "volume_mounts": {"/data": "omnigrid-models"},
            "secret_names": ["hf-access"],
        },
    )
    ref = await provider.submit(request)
    assert ref.execution_id == "sb-modal-1"
    args, kwargs = FakeModalSandbox.last_create
    assert args == ("python", "-c", "print('hello')")
    assert kwargs["timeout"] == 1800
    assert kwargs["memory"] == (8192, 8192)
    assert kwargs["cpu"] == (1, 1)
    assert kwargs["runtime"] == "vm"
    assert kwargs["volumes"]["/data"].name == "omnigrid-models"
    assert kwargs["secrets"][0].name == "hf-access"
    assert (await provider.get_status(ref.execution_id)).state == "running"
    assert "modal log" in await provider.get_logs(ref.execution_id)
    assert await provider.cancel(ref.execution_id) is True


@pytest.mark.asyncio
async def test_modal_sandbox_requires_explicit_paid_compute_approval():
    from app.providers.modal import ModalSandboxProvider

    provider = ModalSandboxProvider("modal-token-id", "modal-token-secret", sdk=FakeModalSDK)
    request = WorkloadRequest(
        job_id="model-train-2", resource=ResourceKind.GPU, max_runtime_minutes=30,
        max_cost_usd=1.0, payload={"command": ["python", "-c", "pass"]},
    )
    with pytest.raises(PermissionError):
        await provider.submit(request)



class FakeAWSBatch:
    def __init__(self):
        self.submitted = None
        self.terminated = []
        self.cancelled = []

    def submit_job(self, **kwargs):
        self.submitted = kwargs
        return {"jobId": "aws-batch-job-1", "jobName": kwargs["jobName"]}

    def describe_job_definitions(self, **kwargs):
        return {"jobDefinitions": [{"jobDefinitionName": "training", "platformCapabilities": ["EC2"]}]}

    def describe_jobs(self, jobs):
        return {"jobs": [{
            "jobId": jobs[0], "status": "RUNNING", "startedAt": 1760000000000,
            "container": {"logStreamName": "stream-1",
                          "logConfiguration": {"options": {"awslogs-group": "/aws/batch/test"}}},
        }]}

    def terminate_job(self, **kwargs):
        self.terminated.append(kwargs)
        return {}

    def cancel_job(self, **kwargs):
        self.cancelled.append(kwargs)
        return {}


class FakeAWSLogs:
    def get_log_events(self, **kwargs):
        return {"events": [{"message": "aws batch log"}], "nextForwardToken": "token-1"}


class FakeAWSQuotas:
    def list_service_quotas(self, **kwargs):
        return {"Quotas": [{"QuotaName": "Concurrent jobs", "Value": 100}]}


class FakeAWSSession:
    def __init__(self):
        self.batch = FakeAWSBatch()
        self.logs = FakeAWSLogs()
        self.quotas = FakeAWSQuotas()

    def client(self, name, region_name=None):
        return {"batch": self.batch, "logs": self.logs, "service-quotas": self.quotas}[name]


@pytest.mark.asyncio
async def test_aws_batch_submit_status_logs_and_cancel():
    from app.providers.aws_batch import AWSBatchProvider

    session = FakeAWSSession()
    provider = AWSBatchProvider(region="us-east-1", session=session)
    request = WorkloadRequest(
        job_id="training-aws-1", resource=ResourceKind.GPU, max_runtime_minutes=120,
        max_cost_usd=5.0,
        payload={
            "paid_compute_approved": True, "estimated_total_usd": 2.25,
            "jobQueue": "gpu-queue", "jobDefinition": "training:3",
            "containerOverrides": {"command": ["python", "train.py"]},
            "retryStrategy": {"attempts": 2},
        },
    )
    ref = await provider.submit(request)
    assert ref.execution_id == "aws-batch-job-1"
    assert session.batch.submitted["timeout"] == {"attemptDurationSeconds": 7200}
    assert session.batch.submitted["jobQueue"] == "gpu-queue"
    status = await provider.get_status(ref.execution_id)
    assert status.state == "running"
    assert status.started_at.year == 2025
    assert "aws batch log" in await provider.get_logs(ref.execution_id)
    assert await provider.cancel(ref.execution_id) is True
    assert session.batch.terminated[0]["jobId"] == ref.execution_id


@pytest.mark.asyncio
async def test_aws_batch_requires_paid_compute_approval():
    from app.providers.aws_batch import AWSBatchProvider

    provider = AWSBatchProvider(region="us-east-1", session=FakeAWSSession())
    request = WorkloadRequest(
        job_id="training-aws-2", resource=ResourceKind.GPU, max_runtime_minutes=60,
        max_cost_usd=1.0, payload={"jobQueue": "gpu-queue", "jobDefinition": "training:3"},
    )
    with pytest.raises(PermissionError):
        await provider.submit(request)



@pytest.mark.asyncio
async def test_azure_ml_job_submit_status_cancel_and_quota():
    from app.providers.azure_ml import AzureMLProvider

    calls = []

    def handler(request):
        calls.append((request.method, request.url.path, request.url.params, request.content))
        if request.method == "PUT":
            return httpx.Response(200, json={"id": "azure-job-1", "properties": {"status": "Queued"}})
        if request.method == "GET" and request.url.path.endswith("/usages"):
            return httpx.Response(200, json={"value": [{
                "name": {"value": "standardNCFamily"},
                "currentValue": 0, "limit": 8, "unit": "Count",
            }]})
        if request.method == "GET":
            return httpx.Response(200, json={"properties": {"status": "Running"}})
        return httpx.Response(202, headers={"Location": "https://management.azure.com/operation/1"})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="https://management.azure.com",
                               headers={"Authorization": "Bearer azure-test-token"})
    provider = AzureMLProvider(
        "azure-test-token", "sub-1", "rg-1", "workspace-1", "eastus", client=client
    )
    request = WorkloadRequest(
        job_id="train-azure-1", resource=ResourceKind.GPU, max_runtime_minutes=60,
        max_cost_usd=4.0,
        payload={
            "paid_compute_approved": True, "estimated_total_usd": 1.50,
            "job_spec": {"properties": {
                "jobType": "Command", "computeId": "/subscriptions/sub-1/computes/gpu-cluster",
                "command": "python train.py",
            }},
        },
    )
    ref = await provider.submit(request)
    assert ref.execution_id == "train-azure-1"
    put_body = __import__("json").loads(next(call[3] for call in calls if call[0] == "PUT"))
    assert put_body["properties"]["limits"]["timeout"] == "PT3600S"
    assert (await provider.get_status(ref.execution_id)).state == "running"
    assert await provider.cancel(ref.execution_id) is True
    usages = await provider.get_quota_usages()
    assert usages["value"][0]["limit"] == 8
    assert any(call[0] == "POST" and call[1].endswith("/cancel") for call in calls)
    await client.aclose()


@pytest.mark.asyncio
async def test_azure_ml_requires_spend_approval_and_delete_confirmation():
    from app.providers.azure_ml import AzureMLProvider

    client = httpx.AsyncClient(transport=httpx.MockTransport(
        lambda request: httpx.Response(200, json={})
    ), base_url="https://management.azure.com")
    provider = AzureMLProvider("azure-token", "sub", "rg", "workspace", "eastus", client=client)
    request = WorkloadRequest(
        job_id="train-azure-2", resource=ResourceKind.CPU, max_runtime_minutes=10,
        max_cost_usd=1.0, payload={"job_spec": {"properties": {"jobType": "Command", "computeId": "cpu"}}},
    )
    with pytest.raises(PermissionError):
        await provider.submit(request)
    with pytest.raises(PermissionError):
        await provider.delete_job("train-azure-2")
    await client.aclose()



class FakeOCIResponse:
    def __init__(self, data):
        self.data = data


class FakeOCIClient:
    def __init__(self):
        self.cancelled = []
        self.created_run = None

    def list_job_shapes(self, compartment_id, **kwargs):
        return FakeOCIResponse([SimpleNamespace(
            name="VM.GPU.A10.1", core_count=15, memory_in_gbs=240,
            gpu_count=1, gpu_description="A10",
        )])

    def create_job_run(self, details, **kwargs):
        self.created_run = details
        return FakeOCIResponse(SimpleNamespace(
            id="ocid1.datasciencejobrun.oc1..run1", lifecycle_state="ACCEPTED"
        ))

    def get_job_run(self, job_run_id):
        return FakeOCIResponse(SimpleNamespace(
            id=job_run_id, lifecycle_state="IN_PROGRESS", job_id="ocid1.datasciencejob.oc1..job1",
            job_log_configuration_details={"log_group_id": "ocid1.loggroup"},
        ))

    def cancel_job_run(self, job_run_id):
        self.cancelled.append(job_run_id)
        return FakeOCIResponse(None)

    def delete_job(self, job_id, **kwargs):
        return FakeOCIResponse(None)

    def delete_job_run(self, job_run_id):
        return FakeOCIResponse(None)


@pytest.mark.asyncio
async def test_oci_data_science_job_run_and_shape_discovery(monkeypatch):
    import sys
    from app.providers.oci import OCIDataScienceProvider

    fake_oci = SimpleNamespace(data_science=SimpleNamespace(
        models=SimpleNamespace(CreateJobRunDetails=lambda **kwargs: SimpleNamespace(**kwargs))
    ))
    monkeypatch.setitem(sys.modules, "oci", fake_oci)
    client = FakeOCIClient()
    provider = OCIDataScienceProvider(compartment_id="ocid1.compartment.oc1..c1", client=client)
    request = WorkloadRequest(
        job_id="oci-training-1", resource=ResourceKind.GPU, max_runtime_minutes=60,
        max_cost_usd=5.0,
        payload={
            "paid_compute_approved": True, "estimated_total_usd": 2.0,
            "job_id": "ocid1.datasciencejob.oc1..job1",
        },
    )
    ref = await provider.submit(request)
    assert ref.execution_id == "ocid1.datasciencejobrun.oc1..run1"
    assert client.created_run.job_id == "ocid1.datasciencejob.oc1..job1"
    offers = await provider.discover_capacity()
    assert offers[0].accelerator == "A10"
    assert offers[0].cpu_cores == 15
    assert (await provider.get_status(ref.execution_id)).state == "in_progress"
    assert await provider.cancel(ref.execution_id) is True
    assert client.cancelled == [ref.execution_id]


@pytest.mark.asyncio
async def test_oci_job_delete_requires_confirmation():
    from app.providers.oci import OCIDataScienceProvider

    provider = OCIDataScienceProvider(compartment_id="ocid1.compartment.oc1..c1", client=FakeOCIClient())
    with pytest.raises(PermissionError):
        await provider.delete_job("ocid1.datasciencejob.oc1..job1")



@pytest.mark.asyncio
async def test_colab_enterprise_runtime_controls_and_compute_quotas():
    from app.providers.colab_enterprise import ColabEnterpriseProvider

    calls = []

    def ai_handler(request):
        calls.append((request.method, request.url.path))
        if request.method == "POST":
            return httpx.Response(200, json={
                "name": "projects/proj-1/locations/us-central1/notebookRuntimes/runtime-1",
                "state": "PROVISIONING",
            })
        return httpx.Response(200, json={"name": "runtime-1", "state": "RUNNING"})

    def compute_handler(request):
        calls.append((request.method, request.url.path))
        return httpx.Response(200, json={"quotas": [
            {"metric": "NVIDIA_T4_GPUS", "limit": 8, "usage": 2},
            {"metric": "GPU_ALL_REGIONS", "limit": 16, "usage": 2},
        ]})

    client = httpx.AsyncClient(transport=httpx.MockTransport(ai_handler),
                               base_url="https://us-central1-aiplatform.googleapis.com")
    compute_client = httpx.AsyncClient(transport=httpx.MockTransport(compute_handler),
                                       base_url="https://compute.googleapis.com")
    provider = ColabEnterpriseProvider(
        "google-oauth", "proj-1", "us-central1",
        client=client, compute_client=compute_client,
    )
    request = WorkloadRequest(
        job_id="ce-runtime-1", resource=ResourceKind.GPU, max_runtime_minutes=60,
        max_cost_usd=5.0,
        payload={
            "paid_compute_approved": True, "estimated_total_usd": 2.0,
            "runtime_body": {"notebookRuntimeTemplate": "projects/proj-1/locations/us-central1/notebookRuntimeTemplates/tpl-1"},
        },
    )
    ref = await provider.submit(request)
    assert ref.execution_id.endswith("/runtime-1")
    assert (await provider.get_status(ref.execution_id)).state == "running"
    assert await provider.cancel(ref.execution_id) is True
    quotas = await provider.get_compute_quotas()
    assert quotas["regional"][0]["metric"] == "NVIDIA_T4_GPUS"
    assert quotas["global"][0]["metric"] == "NVIDIA_T4_GPUS"
    assert any(path.endswith(":stop") for method, path in calls if method == "POST")
    await client.aclose()
    await compute_client.aclose()


@pytest.mark.asyncio
async def test_colab_enterprise_runtime_delete_requires_confirmation():
    from app.providers.colab_enterprise import ColabEnterpriseProvider

    client = httpx.AsyncClient(transport=httpx.MockTransport(
        lambda request: httpx.Response(200, json={})
    ), base_url="https://us-central1-aiplatform.googleapis.com")
    compute_client = httpx.AsyncClient(transport=httpx.MockTransport(
        lambda request: httpx.Response(200, json={})
    ), base_url="https://compute.googleapis.com")
    provider = ColabEnterpriseProvider("token", "project", "us-central1",
                                       client=client, compute_client=compute_client)
    with pytest.raises(PermissionError):
        await provider.delete_runtime("runtime-1")
    await client.aclose()
    await compute_client.aclose()



class FakeDockerContainer:
    def __init__(self):
        self.id = "docker-container-1"
        self.status = "running"
        self.attrs = {"State": {"Status": "running", "ExitCode": None}}
        self.stopped = False

    def reload(self):
        return None

    def logs(self, **kwargs):
        return b"docker worker log"

    def stats(self, **kwargs):
        return {"cpu_stats": {"cpu_usage": {"total_usage": 100}}}

    def stop(self, timeout=10):
        self.stopped = True
        self.status = "exited"

    def restart(self, timeout=10):
        self.status = "running"

    def remove(self, **kwargs):
        return None

    def exec_run(self, command, demux=False):
        return SimpleNamespace(exit_code=0, output=(b"stdout", b"stderr"))


class FakeDockerManager:
    def __init__(self):
        self.created = None
        self.container = FakeDockerContainer()

    def create(self, **kwargs):
        self.created = kwargs
        return self.container

    def get(self, container_id):
        return self.container

    def list(self, **kwargs):
        return [self.container]


class FakeDockerImages:
    def list(self):
        return [SimpleNamespace(tags=["python:3.12-slim"])]

    def pull(self, image):
        return image


class FakeDockerVolumes:
    def get(self, name):
        return SimpleNamespace(name=name)

    def list(self):
        return []


class FakeDockerClient:
    def __init__(self):
        self.containers = FakeDockerManager()
        self.images = FakeDockerImages()
        self.volumes = FakeDockerVolumes()

    def info(self):
        return {"NCPU": 8, "MemTotal": 16 * 1024 ** 3}

    def close(self):
        return None


@pytest.mark.asyncio
async def test_docker_engine_submit_applies_security_and_resource_limits():
    from app.providers.docker_engine import DockerEngineProvider

    client = FakeDockerClient()
    provider = DockerEngineProvider(client=client, allowed_images={"python:3.12-slim"})
    request = WorkloadRequest(
        job_id="local-job-1", resource=ResourceKind.CPU, max_runtime_minutes=30,
        max_cost_usd=0,
        payload={
            "image": "python:3.12-slim", "command": ["python", "-c", "print(1)"],
            "cpu_cores": 2, "memory_mib": 2048, "pids_limit": 128,
            "network": "none", "volume_mounts": {"/data": "models-volume"},
        },
    )
    ref = await provider.submit(request)
    assert ref.execution_id == "docker-container-1"
    config = client.containers.created
    assert config["privileged"] is False
    assert config["read_only"] is True
    assert config["cap_drop"] == ["ALL"]
    assert config["security_opt"] == ["no-new-privileges:true"]
    assert config["user"] == "10001:10001"
    assert config["nano_cpus"] == 2_000_000_000
    assert config["mem_limit"] == "2048m"
    assert config["volumes"]["models-volume"]["bind"] == "/data"
    assert "ports" in config and config["ports"] is None
    assert (await provider.get_status(ref.execution_id)).state == "running"
    assert "docker worker log" in await provider.get_logs(ref.execution_id)
    assert await provider.cancel(ref.execution_id) is True


@pytest.mark.asyncio
async def test_docker_engine_blocks_unapproved_image_and_insecure_rootfs():
    from app.providers.docker_engine import DockerEngineProvider

    provider = DockerEngineProvider(client=FakeDockerClient())
    base = dict(job_id="docker-job-2", resource=ResourceKind.CPU, max_runtime_minutes=10, max_cost_usd=0)
    with pytest.raises(PermissionError):
        await provider.submit(WorkloadRequest(**base, payload={
            "image": "evil:latest", "command": ["sh", "-c", "id"],
        }))
    with pytest.raises(PermissionError):
        await provider.submit(WorkloadRequest(**base, payload={
            "image": "python:3.12-slim", "command": ["python", "-c", "pass"],
            "read_only": False,
        }))


@pytest.mark.asyncio
async def test_docker_engine_host_capacity_and_volume_delete_confirmation():
    from app.providers.docker_engine import DockerEngineProvider

    provider = DockerEngineProvider(docker_host="ssh://worker@example.com", client=FakeDockerClient(),
                                    provider_id="ssh_vps")
    offer = (await provider.discover_capacity())[0]
    assert offer.cpu_cores == 8
    assert offer.memory_gib == 16
    assert offer.provider == "ssh_vps"
    with pytest.raises(PermissionError):
        await provider.delete_volume("models-volume")



@pytest.mark.asyncio
async def test_docker_engine_rejects_root_and_unapproved_runtime():
    from app.providers.docker_engine import DockerEngineProvider

    provider = DockerEngineProvider(client=FakeDockerClient())
    base = dict(job_id="docker-job-3", resource=ResourceKind.CPU, max_runtime_minutes=10, max_cost_usd=0)
    with pytest.raises(PermissionError):
        await provider.submit(WorkloadRequest(**base, payload={
            "image": "python:3.12-slim", "command": ["python", "-c", "pass"], "user": "root",
        }))
    with pytest.raises(PermissionError):
        await provider.submit(WorkloadRequest(**base, payload={
            "image": "python:3.12-slim", "command": ["python", "-c", "pass"], "runtime": "privileged",
        }))



@pytest.mark.asyncio
async def test_runpod_cli_logs_and_serverless_controls():
    calls = []

    async def cli_runner(args, env, timeout):
        calls.append((args, env, timeout))
        if args == ["--version"]:
            return SimpleNamespace(returncode=0, stdout="runpodctl version v2.10.0", stderr="")
        if args[:2] == ["pod", "logs"]:
            return SimpleNamespace(returncode=0, stdout='{"source":"container","message":"hello"}\n', stderr="")
        if args[:2] == ["serverless", "health"]:
            return SimpleNamespace(returncode=0, stdout='{"workers":1,"healthy":true}', stderr="")
        if args[:2] == ["serverless", "run"]:
            return SimpleNamespace(returncode=0, stdout='{"id":"job-1"}', stderr="")
        return SimpleNamespace(returncode=0, stdout='{"status":"COMPLETED"}', stderr="")

    client = httpx.AsyncClient(transport=httpx.MockTransport(
        lambda request: httpx.Response(200, json={})
    ), base_url="https://rest.runpod.io/v1")
    provider = RunPodProvider("runpod-key", client=client, cli_runner=cli_runner)
    assert (await provider.validate_cli_version())["version"] == "2.10.0"
    logs = await provider.get_pod_logs("pod-1", tail=50, source="container")
    assert logs[0]["message"] == "hello"
    health = await provider.get_serverless_health("endpoint-1")
    assert health["healthy"] is True
    with pytest.raises(PermissionError):
        await provider.run_serverless("endpoint-1", {"input": "x"})
    result = await provider.run_serverless(
        "endpoint-1", {"input": "x"}, paid_compute_approved=True,
        estimated_total_usd=0.1, max_cost_usd=1.0,
    )
    assert result["result"]["id"] == "job-1"
    assert calls[-1][0][:3] == ["serverless", "run", "endpoint-1"]
    assert calls[-1][1]["RUNPOD_API_KEY"] == "runpod-key"
    await client.aclose()
