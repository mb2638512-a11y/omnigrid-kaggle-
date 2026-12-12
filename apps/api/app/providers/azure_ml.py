"""Azure Machine Learning Jobs REST adapter (ARM API 2025-12-01)."""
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


class AzureMLProvider:
    name = "azure_ml"
    API_VERSION = "2025-12-01"
    USAGES_API_VERSION = "2026-03-01"

    def __init__(self, access_token: str, subscription_id: str,
                 resource_group: str, workspace_name: str, region: str,
                 client: httpx.AsyncClient | None = None,
                 base_url: str = "https://management.azure.com"):
        if not all([access_token, subscription_id, resource_group, workspace_name, region]):
            raise ValueError("Azure access token, subscription, resource group, workspace and region are required.")
        self.access_token = access_token
        self.subscription_id = subscription_id
        self.resource_group = resource_group
        self.workspace_name = workspace_name
        self.region = region
        self.base_url = base_url.rstrip("/")
        self.client = client or httpx.AsyncClient(
            base_url=self.base_url,
            headers={"Authorization": f"Bearer {access_token}", "Accept": "application/json"},
            timeout=httpx.Timeout(60.0, connect=15.0),
        )
        self._owns_client = client is None

    async def close(self):
        if self._owns_client:
            await self.client.aclose()

    @property
    def workspace_jobs_path(self):
        return (
            f"/subscriptions/{quote(self.subscription_id, safe='')}"
            f"/resourceGroups/{quote(self.resource_group, safe='')}"
            "/providers/Microsoft.MachineLearningServices"
            f"/workspaces/{quote(self.workspace_name, safe='')}/jobs"
        )

    async def _request(self, method: str, path: str, **kwargs):
        response = await self.client.request(method, path, **kwargs)
        if response.status_code >= 400:
            raise RuntimeError(f"Azure ML API {response.status_code}: {response.text[:1200]}")
        if response.status_code in {202, 204} or not response.content:
            return {"status_code": response.status_code,
                    "operation_location": response.headers.get("Location"),
                    "retry_after": response.headers.get("Retry-After")}
        return response.json()

    async def capabilities(self):
        return {
            "api_version": self.API_VERSION,
            "jobs": ["create_or_update", "get", "list", "cancel", "delete"],
            "quota": "subscription/region usage endpoint exposes resource-family usage and limits",
            "logs": "no generic logs endpoint; outputs and services are job-specific",
            "job_types": ["Command", "Sweep", "Pipeline", "AutoML", "Spark"],
            "billing": "Azure subscription; pre-launch price estimate must be supplied from approved pricing source",
        }

    async def list_jobs(self, **filters):
        allowed = {"skip", "jobType", "tag", "listViewType", "properties"}
        unknown = set(filters) - allowed
        if unknown:
            raise ValueError(f"Unsupported Azure ML list filters: {sorted(unknown)}")
        params = {"api-version": self.API_VERSION}
        if "skip" in filters:
            params["$skip"] = filters["skip"]
        params.update({k: v for k, v in filters.items() if k != "skip"})
        return await self._request("GET", self.workspace_jobs_path, params=params)

    async def get_job(self, job_name: str):
        return await self._request(
            "GET", f"{self.workspace_jobs_path}/{quote(job_name, safe='')}",
            params={"api-version": self.API_VERSION},
        )

    async def get_quota_usages(self):
        path = (
            f"/subscriptions/{quote(self.subscription_id, safe='')}"
            "/providers/Microsoft.MachineLearningServices"
            f"/locations/{quote(self.region, safe='')}/usages"
        )
        return await self._request("GET", path, params={"api-version": self.USAGES_API_VERSION})

    async def discover_capacity(self):
        # Usage quotas are not guaranteed live VM capacity; keep offers empty until
        # a compute SKU availability endpoint is integrated.
        return []

    async def read_quota(self, resource: ResourceKind):
        return QuotaSnapshot(
            provider=self.name,
            account_ref=f"azure:{self.subscription_id}:{self.region}",
            resource=resource, limit_hours=None, consumed_hours=None,
            available_hours=None, window_resets_at=None,
            observed_at=datetime.now(timezone.utc), confidence=QuotaConfidence.UNKNOWN,
            source="Call get_quota_usages for subscription/region VM-family quota counts; those are not GPU-hour balances.",
        )

    @staticmethod
    def _require_budget(approved: bool, estimate: float | None, ceiling: float | None):
        if approved is not True:
            raise PermissionError("Explicit Azure paid-compute approval is required.")
        if estimate is None or ceiling is None or ceiling <= 0:
            raise ValueError("A live Azure price estimate and positive max_cost_usd ceiling are required.")
        if float(estimate) < 0 or float(estimate) > ceiling:
            raise ValueError("Azure estimated spend exceeds the approved budget.")

    async def submit(self, workload: WorkloadRequest):
        payload = dict(workload.payload or {})
        self._require_budget(
            payload.pop("paid_compute_approved", False),
            payload.pop("estimated_total_usd", None),
            workload.max_cost_usd,
        )
        job_name = payload.pop("job_name", None) or re.sub(
            r"[^A-Za-z0-9_-]", "-", workload.job_id
        )[:80]
        job_spec = payload.pop("job_spec", None)
        if payload:
            raise ValueError(f"Unsupported Azure ML submit options: {sorted(payload)}")
        if not isinstance(job_spec, dict) or not isinstance(job_spec.get("properties"), dict):
            raise ValueError("job_spec must be an Azure ML JobBase object with properties.")
        properties = job_spec["properties"]
        if not properties.get("jobType"):
            raise ValueError("Azure ML job_spec.properties.jobType is required.")
        if not properties.get("computeId") and not properties.get("resources", {}).get("instanceType"):
            raise ValueError("Azure ML job_spec requires computeId or a serverless resources.instanceType.")
        if workload.max_runtime_minutes is None or not 1 <= workload.max_runtime_minutes <= 30 * 24 * 60:
            raise ValueError("Azure ML max_runtime_minutes must be between 1 minute and 30 days.")
        if properties.get("jobType") == "Command":
            limits = properties.setdefault("limits", {"jobLimitsType": "Command"})
            limits.setdefault("jobLimitsType", "Command")
            limits["timeout"] = f"PT{workload.max_runtime_minutes * 60}S"
        result = await self._request(
            "PUT", f"{self.workspace_jobs_path}/{quote(job_name, safe='')}",
            params={"api-version": self.API_VERSION}, json=job_spec,
        )
        return ExecutionRef(
            provider=self.name, execution_id=job_name,
            submitted_at=datetime.now(timezone.utc),
            metadata={"job_id": result.get("id"), "status": result.get("properties", {}).get("status")},
        )

    async def get_status(self, execution_id: str):
        job = await self.get_job(execution_id)
        properties = job.get("properties", {})
        return ExecutionStatus(
            execution_id=execution_id,
            state=str(properties.get("status", "unknown")).lower(),
            message=properties.get("error", {}).get("message") if properties.get("error") else None,
        )

    async def cancel(self, execution_id: str):
        job = await self.get_job(execution_id)
        state = str(job.get("properties", {}).get("status", "")).lower()
        if state in {"completed", "failed", "canceled"}:
            return False
        await self._request(
            "POST", f"{self.workspace_jobs_path}/{quote(execution_id, safe='')}/cancel",
            params={"api-version": self.API_VERSION},
        )
        return True

    async def delete_job(self, execution_id: str, confirmed: bool = False):
        if not confirmed:
            raise PermissionError("Deleting an Azure ML job requires explicit confirmation.")
        return await self._request(
            "DELETE", f"{self.workspace_jobs_path}/{quote(execution_id, safe='')}",
            params={"api-version": self.API_VERSION},
        )

    async def get_logs(self, execution_id: str):
        job = await self.get_job(execution_id)
        properties = job.get("properties", {})
        outputs = properties.get("outputs", {})
        services = properties.get("services", {})
        return {"outputs": outputs, "services": services,
                "message": "Use the returned storage URI or service endpoint for provider-specific logs."}

    async def collect_outputs(self, execution_id: str):
        job = await self.get_job(execution_id)
        return job.get("properties", {}).get("outputs", {})
