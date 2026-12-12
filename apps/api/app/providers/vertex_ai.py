"""Google Vertex AI Custom Jobs REST adapter."""
from __future__ import annotations

import re
from datetime import datetime, timezone
from urllib.parse import quote
from typing import Any

import httpx

from .base import (
    CapacityOffer, ExecutionRef, ExecutionStatus, QuotaConfidence,
    QuotaSnapshot, ResourceKind, WorkloadRequest,
)


class VertexAIProvider:
    name = "vertex_ai"

    def __init__(self, access_token: str, project_id: str, region: str,
                 client: httpx.AsyncClient | None = None,
                 compute_client: httpx.AsyncClient | None = None,
                 quota_client: httpx.AsyncClient | None = None):
        if not all([access_token, project_id, region]):
            raise ValueError("Google OAuth access token, project_id and region are required.")
        self.access_token = access_token
        self.project_id = project_id
        self.region = region
        headers = {"Authorization": f"Bearer {access_token}", "Accept": "application/json"}
        self._owns_client = client is None
        self._owns_compute_client = compute_client is None
        self._owns_quota_client = quota_client is None
        self.client = client or httpx.AsyncClient(
            base_url=f"https://{region}-aiplatform.googleapis.com",
            headers=headers, timeout=httpx.Timeout(60.0, connect=15.0),
        )
        self.compute_client = compute_client or httpx.AsyncClient(
            base_url="https://compute.googleapis.com",
            headers=headers, timeout=httpx.Timeout(30.0, connect=10.0),
        )
        self.quota_client = quota_client or httpx.AsyncClient(
            base_url="https://serviceusage.googleapis.com",
            headers=headers, timeout=httpx.Timeout(30.0, connect=10.0),
        )

    async def close(self):
        if self._owns_client:
            await self.client.aclose()
        if self._owns_compute_client:
            await self.compute_client.aclose()
        if self._owns_quota_client:
            await self.quota_client.aclose()

    @property
    def root(self):
        return f"/v1/projects/{quote(self.project_id, safe='')}/locations/{quote(self.region, safe='')}"

    async def _request(self, client: httpx.AsyncClient, method: str, path: str, **kwargs):
        response = await client.request(method, path, **kwargs)
        if response.status_code >= 400:
            raise RuntimeError(f"Vertex AI API {response.status_code}: {response.text[:1200]}")
        if response.status_code in {202, 204} or not response.content:
            return {"status_code": response.status_code,
                    "operation": response.headers.get("Location")}
        return response.json()

    async def capabilities(self):
        return {
            "jobs": ["create", "list", "get", "cancel", "delete"],
            "resources": ["worker_pool_specs", "machine_type", "accelerator_type_count", "persistent_resource", "spot_scheduling"],
            "interactive": ["web_access_uris", "dashboard_access"],
            "quota": ["Compute Engine regional/global GPU quotas", "Vertex AI Service Usage quota limits"],
            "logs": "job log metadata and web access URIs; full log retrieval requires Cloud Logging integration",
            "billing": "Google Cloud project billing; GPU/CPU/disk usage",
        }

    async def list_custom_jobs(self, **filters):
        allowed = {"filter", "pageSize", "pageToken", "readMask", "orderBy"}
        unknown = set(filters) - allowed
        if unknown:
            raise ValueError(f"Unsupported Vertex AI CustomJob filters: {sorted(unknown)}")
        return await self._request(
            self.client, "GET", f"{self.root}/customJobs", params=filters
        )

    async def get_custom_job(self, job_name: str):
        return await self._request(
            self.client, "GET", f"/v1/{quote(job_name, safe='/')}"
        )

    async def get_compute_quotas(self):
        regional = await self._request(
            self.compute_client, "GET",
            f"/compute/v1/projects/{quote(self.project_id, safe='')}/regions/{quote(self.region, safe='')}",
        )
        global_quotas = await self._request(
            self.compute_client, "GET",
            f"/compute/v1/projects/{quote(self.project_id, safe='')}",
        )
        return {"regional": regional.get("quotas", []),
                "global": global_quotas.get("quotas", [])}

    async def get_vertex_quota_limits(self, page_size: int = 200, page_token: str | None = None):
        parent = f"projects/{quote(self.project_id, safe='')}/services/aiplatform.googleapis.com"
        params = {"view": "FULL", "pageSize": min(max(page_size, 1), 200)}
        if page_token:
            params["pageToken"] = page_token
        return await self._request(
            self.quota_client, "GET",
            f"/v1beta1/{parent}/consumerQuotaMetrics", params=params,
        )

    async def discover_capacity(self):
        # Quota is not placement capacity; Vertex schedules against live regional supply.
        return []

    async def read_quota(self, resource: ResourceKind):
        return QuotaSnapshot(
            provider=self.name, account_ref=f"gcp:{self.project_id}:{self.region}",
            resource=resource, limit_hours=None, consumed_hours=None,
            available_hours=None, window_resets_at=None,
            observed_at=datetime.now(timezone.utc), confidence=QuotaConfidence.UNKNOWN,
            source="Call get_compute_quotas for project/region GPU and CPU quota counts; these are not GPU-hour balances.",
        )

    @staticmethod
    def _require_budget(approved: bool, estimate: float | None, ceiling: float | None):
        if approved is not True:
            raise PermissionError("Explicit Vertex AI paid-compute approval is required.")
        if estimate is None or ceiling is None or ceiling <= 0:
            raise ValueError("A live Vertex AI price estimate and positive max_cost_usd ceiling are required.")
        if float(estimate) < 0 or float(estimate) > ceiling:
            raise ValueError("Vertex AI estimated spend exceeds the approved budget.")

    async def submit(self, workload: WorkloadRequest):
        payload = dict(workload.payload or {})
        job_body = payload.pop("job_body", None)
        approved = payload.pop("paid_compute_approved", False)
        estimate = payload.pop("estimated_total_usd", None)
        if payload:
            raise ValueError(f"Unsupported Vertex AI submit options: {sorted(payload)}")
        self._require_budget(approved, estimate, workload.max_cost_usd)
        if not isinstance(job_body, dict) or not job_body.get("displayName"):
            raise ValueError("job_body must be a native Vertex AI CustomJob with displayName.")
        job_spec = job_body.get("jobSpec")
        if not isinstance(job_spec, dict) or not job_spec.get("workerPoolSpecs"):
            raise ValueError("job_body.jobSpec.workerPoolSpecs is required.")
        if workload.max_runtime_minutes is None or workload.max_runtime_minutes <= 0:
            raise ValueError("A finite max_runtime_minutes is required.")
        scheduling = job_spec.setdefault("scheduling", {})
        scheduling["timeout"] = f"{workload.max_runtime_minutes * 60}s"
        custom_job_id = re.sub(r"[^a-z0-9-]", "-", workload.job_id.lower()).strip("-")[:63] or "omnigrid-job"
        result = await self._request(
            self.client, "POST", f"{self.root}/customJobs",
            params={"customJobId": custom_job_id}, json=job_body,
        )
        name = result.get("name")
        if not name:
            raise RuntimeError("Vertex AI create response did not include a CustomJob resource name.")
        return ExecutionRef(
            provider=self.name, execution_id=name,
            submitted_at=datetime.now(timezone.utc),
            metadata={"state": result.get("state"), "web_access_uris": result.get("webAccessUris", {})},
        )

    async def get_status(self, execution_id: str):
        job = await self.get_custom_job(execution_id)
        state = str(job.get("state", "UNKNOWN")).lower()
        return ExecutionStatus(
            execution_id=execution_id, state=state,
            message=job.get("error", {}).get("message") if job.get("error") else None,
        )

    async def cancel(self, execution_id: str):
        await self._request(
            self.client, "POST",
            f"/v1/{quote(execution_id, safe='/')}:cancel",
        )
        return True

    async def delete_job(self, execution_id: str, confirmed: bool = False):
        if not confirmed:
            raise PermissionError("Deleting a Vertex AI CustomJob requires explicit confirmation.")
        return await self._request(
            self.client, "DELETE", f"/v1/{quote(execution_id, safe='/')}"
        )

    async def get_logs(self, execution_id: str):
        job = await self.get_custom_job(execution_id)
        return {
            "state": job.get("state"),
            "web_access_uris": job.get("webAccessUris", {}),
            "job_spec": job.get("jobSpec", {}),
            "message": "Use Cloud Logging or the interactive web access URI for full training logs.",
        }

    async def collect_outputs(self, execution_id: str):
        job = await self.get_custom_job(execution_id)
        return job.get("jobSpec", {}).get("baseOutputDirectory", {})
