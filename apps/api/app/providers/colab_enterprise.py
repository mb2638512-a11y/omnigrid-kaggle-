"""Google Colab Enterprise REST adapter using Vertex AI + Compute Engine APIs."""
from __future__ import annotations

from datetime import datetime, timezone
from urllib.parse import quote
from typing import Any

import httpx

from .base import (
    CapacityOffer, ExecutionRef, ExecutionStatus, QuotaConfidence,
    QuotaSnapshot, ResourceKind, WorkloadRequest,
)


class ColabEnterpriseProvider:
    name = "colab_enterprise"

    def __init__(self, access_token: str, project_id: str, region: str,
                 client: httpx.AsyncClient | None = None,
                 compute_client: httpx.AsyncClient | None = None):
        if not all([access_token, project_id, region]):
            raise ValueError("Google OAuth access token, project_id and region are required.")
        self.access_token = access_token
        self.project_id = project_id
        self.region = region
        headers = {"Authorization": f"Bearer {access_token}", "Accept": "application/json"}
        self._owns_client = client is None
        self._owns_compute_client = compute_client is None
        self.client = client or httpx.AsyncClient(
            base_url=f"https://{region}-aiplatform.googleapis.com",
            headers=headers, timeout=httpx.Timeout(60.0, connect=15.0),
        )
        self.compute_client = compute_client or httpx.AsyncClient(
            base_url="https://compute.googleapis.com",
            headers=headers, timeout=httpx.Timeout(30.0, connect=10.0),
        )

    async def close(self):
        if self._owns_client:
            await self.client.aclose()
        if self._owns_compute_client:
            await self.compute_client.aclose()

    @property
    def root(self):
        return f"/v1/projects/{quote(self.project_id, safe='')}/locations/{quote(self.region, safe='')}"

    async def _request(self, client: httpx.AsyncClient, method: str, path: str, **kwargs):
        response = await client.request(method, path, **kwargs)
        if response.status_code >= 400:
            raise RuntimeError(f"Colab Enterprise API {response.status_code}: {response.text[:1200]}")
        if response.status_code in {202, 204} or not response.content:
            return {"status_code": response.status_code,
                    "operation": response.headers.get("Location"),
                    "retry_after": response.headers.get("Retry-After")}
        return response.json()

    async def capabilities(self):
        return {
            "api": "Vertex AI Colab Enterprise REST v1",
            "runtime_templates": ["create", "list", "get", "update", "delete"],
            "runtimes": ["create", "list", "get", "start", "stop", "upgrade", "delete"],
            "notebook_execution_jobs": ["create", "list", "get", "delete"],
            "quotas": ["Compute Engine regional quotas", "GPU_ALL_REGIONS global quota"],
            "request_limits": {"resource_management_per_minute": 600, "job_or_lro_per_minute": 60},
            "notebook_import_limit_mb": 20,
            "default_runtime_limit": "one CPU and one accelerator default runtime per user/project/region",
            "billing": "Google Cloud project billing; runtime VM, accelerator and disk charges",
        }

    async def list_runtime_templates(self, **filters):
        allowed = {"pageSize", "pageToken", "filter", "orderBy"}
        unknown = set(filters) - allowed
        if unknown:
            raise ValueError(f"Unsupported Colab Enterprise template filters: {sorted(unknown)}")
        return await self._request(self.client, "GET", f"{self.root}/notebookRuntimeTemplates", params=filters)

    async def create_runtime_template(self, template_body: dict[str, Any], paid_compute_approved: bool = False,
                                      estimated_total_usd: float | None = None,
                                      max_cost_usd: float | None = None):
        self._require_budget(paid_compute_approved, estimated_total_usd, max_cost_usd)
        if not isinstance(template_body, dict) or not template_body.get("displayName"):
            raise ValueError("A native NotebookRuntimeTemplate body with displayName is required.")
        return await self._request(self.client, "POST", f"{self.root}/notebookRuntimeTemplates", json=template_body)

    async def get_runtime_template(self, template_name: str):
        return await self._request(self.client, "GET", f"/v1/{quote(template_name, safe='/')}")

    async def update_runtime_template(self, template_name: str, changes: dict[str, Any],
                                     update_mask: str,
                                     paid_compute_approved: bool = False,
                                     estimated_total_usd: float | None = None,
                                     max_cost_usd: float | None = None):
        self._require_budget(paid_compute_approved, estimated_total_usd, max_cost_usd)
        if not isinstance(changes, dict) or not changes or not update_mask:
            raise ValueError("Template changes and update_mask are required.")
        return await self._request(
            self.client, "PATCH", f"/v1/{quote(template_name, safe='/')}",
            params={"updateMask": update_mask}, json=changes,
        )

    async def delete_runtime_template(self, template_name: str, confirmed: bool = False):
        if not confirmed:
            raise PermissionError("Deleting a Colab Enterprise runtime template requires confirmation.")
        return await self._request(self.client, "DELETE", f"/v1/{quote(template_name, safe='/')}")

    async def list_runtimes(self, **filters):
        allowed = {"pageSize", "pageToken", "filter", "orderBy"}
        unknown = set(filters) - allowed
        if unknown:
            raise ValueError(f"Unsupported Colab Enterprise runtime filters: {sorted(unknown)}")
        return await self._request(self.client, "GET", f"{self.root}/notebookRuntimes", params=filters)

    async def get_runtime(self, runtime_name: str):
        return await self._request(self.client, "GET", f"/v1/{quote(runtime_name, safe='/')}")

    async def get_operation(self, operation_name: str):
        return await self._request(self.client, "GET", f"/v1/{quote(operation_name, safe='/')}")

    async def create_runtime(self, runtime_body: dict[str, Any],
                             paid_compute_approved: bool = False,
                             estimated_total_usd: float | None = None,
                             max_cost_usd: float | None = None):
        self._require_budget(paid_compute_approved, estimated_total_usd, max_cost_usd)
        if not isinstance(runtime_body, dict) or not runtime_body:
            raise ValueError("A native NotebookRuntime body is required.")
        return await self._request(self.client, "POST", f"{self.root}/notebookRuntimes", json=runtime_body)

    async def start_runtime(self, runtime_id: str, paid_compute_approved: bool = False,
                            estimated_total_usd: float | None = None,
                            max_cost_usd: float | None = None):
        self._require_budget(paid_compute_approved, estimated_total_usd, max_cost_usd)
        return await self._request(self.client, "POST",
                                   f"{self.root}/notebookRuntimes/{quote(runtime_id, safe='')}:start")

    async def stop_runtime(self, runtime_id: str):
        return await self._request(self.client, "POST",
                                   f"{self.root}/notebookRuntimes/{quote(runtime_id, safe='')}:stop")

    async def upgrade_runtime(self, runtime_id: str, paid_compute_approved: bool = False,
                              estimated_total_usd: float | None = None,
                              max_cost_usd: float | None = None):
        self._require_budget(paid_compute_approved, estimated_total_usd, max_cost_usd)
        return await self._request(self.client, "POST",
                                   f"{self.root}/notebookRuntimes/{quote(runtime_id, safe='')}:upgrade")

    async def delete_runtime(self, runtime_id: str, confirmed: bool = False):
        if not confirmed:
            raise PermissionError("Deleting a Colab Enterprise runtime is destructive and requires confirmation.")
        return await self._request(self.client, "DELETE",
                                   f"{self.root}/notebookRuntimes/{quote(runtime_id, safe='')}")

    async def create_execution_job(self, execution_body: dict[str, Any],
                                   paid_compute_approved: bool = False,
                                   estimated_total_usd: float | None = None,
                                   max_cost_usd: float | None = None):
        self._require_budget(paid_compute_approved, estimated_total_usd, max_cost_usd)
        if not isinstance(execution_body, dict) or not execution_body:
            raise ValueError("A native NotebookExecutionJob body is required.")
        return await self._request(self.client, "POST", f"{self.root}/notebookExecutionJobs",
                                   json=execution_body)

    async def list_execution_jobs(self, **filters):
        allowed = {"pageSize", "pageToken", "filter", "orderBy"}
        unknown = set(filters) - allowed
        if unknown:
            raise ValueError(f"Unsupported notebook execution filters: {sorted(unknown)}")
        return await self._request(self.client, "GET", f"{self.root}/notebookExecutionJobs",
                                   params=filters)

    async def get_execution_job(self, job_name: str):
        return await self._request(
            self.client, "GET", f"/v1/{quote(job_name, safe='/')}"
        )

    async def delete_execution_job(self, job_id: str, confirmed: bool = False):
        if not confirmed:
            raise PermissionError("Deleting a notebook execution job requires confirmation.")
        return await self._request(self.client, "DELETE",
                                   f"{self.root}/notebookExecutionJobs/{quote(job_id, safe='')}")

    async def get_compute_quotas(self):
        regional = await self._request(
            self.compute_client, "GET",
            f"/compute/v1/projects/{quote(self.project_id, safe='')}/regions/{quote(self.region, safe='')}",
        )
        global_quotas = await self._request(
            self.compute_client, "GET",
            f"/compute/v1/projects/{quote(self.project_id, safe='')}",
        )
        return {
            "regional": regional.get("quotas", []),
            "global": global_quotas.get("quotas", []),
            "important_global_gpu_quota": "GPU_ALL_REGIONS",
        }

    async def discover_capacity(self):
        templates = await self.list_runtime_templates(pageSize=100)
        # Templates describe configured machine shapes, not live placement capacity.
        return []

    async def read_quota(self, resource: ResourceKind):
        return QuotaSnapshot(
            provider=self.name, account_ref=f"gcp:{self.project_id}:{self.region}",
            resource=resource, limit_hours=None, consumed_hours=None,
            available_hours=None, window_resets_at=None,
            observed_at=datetime.now(timezone.utc), confidence=QuotaConfidence.UNKNOWN,
            source="Call get_compute_quotas for Compute Engine regional and GPU_ALL_REGIONS quotas; these are resource counts, not GPU-hour balances.",
        )

    @staticmethod
    def _require_budget(approved: bool, estimate: float | None, ceiling: float | None):
        if approved is not True:
            raise PermissionError("Explicit Google Cloud paid-compute approval is required.")
        if estimate is None or ceiling is None or ceiling <= 0:
            raise ValueError("A live Google Cloud price estimate and positive max_cost_usd ceiling are required.")
        if float(estimate) < 0 or float(estimate) > ceiling:
            raise ValueError("Estimated Google Cloud spend exceeds the approved budget.")

    async def submit(self, workload: WorkloadRequest):
        payload = dict(workload.payload or {})
        runtime_body = payload.pop("runtime_body", None)
        execution_body = payload.pop("execution_job_body", None)
        approved = payload.pop("paid_compute_approved", False)
        estimate = payload.pop("estimated_total_usd", None)
        if payload or bool(runtime_body) == bool(execution_body):
            raise ValueError("Provide exactly one of runtime_body or execution_job_body.")
        if execution_body:
            result = await self.create_execution_job(
                execution_body, paid_compute_approved=approved,
                estimated_total_usd=estimate, max_cost_usd=workload.max_cost_usd,
            )
        else:
            result = await self.create_runtime(
                runtime_body, paid_compute_approved=approved,
                estimated_total_usd=estimate, max_cost_usd=workload.max_cost_usd,
            )
        name = result.get("name")
        if not name:
            name = result.get("operation", "colab-enterprise-create-operation")
        return ExecutionRef(
            provider=self.name, execution_id=str(name),
            submitted_at=datetime.now(timezone.utc), metadata={"runtime": result},
        )

    async def get_status(self, execution_id: str):
        if "/operations/" in execution_id:
            operation = await self.get_operation(execution_id)
            if not operation.get("done", False):
                return ExecutionStatus(execution_id=execution_id, state="provisioning")
            error = operation.get("error")
            return ExecutionStatus(
                execution_id=execution_id,
                state="failed" if error else "succeeded",
                message=error.get("message") if error else None,
            )
        if "/notebookExecutionJobs/" in execution_id:
            job = await self.get_execution_job(execution_id)
            return ExecutionStatus(execution_id=execution_id,
                                   state=str(job.get("state", "unknown")).lower())
        runtime = await self.get_runtime(execution_id)
        return ExecutionStatus(execution_id=execution_id,
                               state=str(runtime.get("state", "unknown")).lower())

    async def cancel(self, execution_id: str):
        if "/operations/" in execution_id:
            await self._request(self.client, "POST",
                                f"/v1/{quote(execution_id, safe='/')}:cancel")
            return True
        if "/notebookExecutionJobs/" in execution_id:
            return False
        if execution_id.startswith("projects/"):
            await self.stop_runtime(execution_id.rsplit("/", 1)[-1])
            return True
        return False

    async def get_logs(self, execution_id: str):
        return {"message": "Colab Enterprise notebook execution output is stored in its configured output location."}

    async def collect_outputs(self, execution_id: str):
        return []
