"""OCI Data Science Jobs adapter using the official OCI Python SDK."""
from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timezone
from typing import Any

from .base import (
    CapacityOffer, ExecutionRef, ExecutionStatus, QuotaConfidence,
    QuotaSnapshot, ResourceKind, WorkloadRequest,
)


class OCIDataScienceProvider:
    name = "oci"

    def __init__(self, config: dict[str, Any] | None = None,
                 compartment_id: str | None = None,
                 client: Any = None, signer: Any = None,
                 limits_client: Any = None):
        if client is None:
            if not config and signer is None:
                raise ValueError("OCI config or workload/resource principal signer is required.")
            try:
                import oci
            except ImportError as exc:
                raise RuntimeError("Install oci to enable OCI Data Science jobs.") from exc
            client = oci.data_science.DataScienceClient(config or {}, signer=signer)
        if not compartment_id:
            raise ValueError("OCI compartment_id is required.")
        self.client = client
        self.compartment_id = compartment_id
        self.config = config or {}
        self.signer = signer
        self.limits_client = limits_client

    async def capabilities(self):
        return {
            "jobs": ["create_template", "run", "get", "list", "cancel_run", "delete_template"],
            "shapes": ["list_job_shapes"],
            "limits": ["list_services", "list_limit_definitions", "list_limit_values", "get_resource_availability"],
            "job_runs": ["create", "get", "list", "cancel", "delete"],
            "logs": "job log configuration metadata; generic log streaming requires OCI Logging integration",
            "quota": "tenancy/compartment and regional limits; not a universal GPU-hour balance",
        }

    @staticmethod
    def _data(response):
        return getattr(response, "data", response)

    def _get_limits_client(self):
        if self.limits_client is None:
            try:
                import oci
            except ImportError as exc:
                raise RuntimeError("Install oci to enable tenancy quota discovery.") from exc
            self.limits_client = oci.limits.LimitsClient(self.config, signer=self.signer)
        return self.limits_client

    async def list_limit_services(self, **filters):
        allowed = {"limit", "page", "sort_by", "sort_order", "subscription_id"}
        unknown = set(filters) - allowed
        if unknown:
            raise ValueError(f"Unsupported OCI limit-service filters: {sorted(unknown)}")
        response = await asyncio.to_thread(
            self._get_limits_client().list_services,
            compartment_id=self.compartment_id, **filters
        )
        return self._data(response)

    async def list_limit_definitions(self, service_name: str = "datascience", **filters):
        allowed = {"limit", "page", "sort_by", "sort_order", "subscription_id", "name"}
        unknown = set(filters) - allowed
        if unknown:
            raise ValueError(f"Unsupported OCI limit-definition filters: {sorted(unknown)}")
        response = await asyncio.to_thread(
            self._get_limits_client().list_limit_definitions,
            compartment_id=self.compartment_id, service_name=service_name, **filters
        )
        return self._data(response)

    async def list_limit_values(self, service_name: str = "datascience", **filters):
        allowed = {"limit", "page", "scope_type", "availability_domain", "subscription_id", "external_location", "name", "sort_by", "sort_order"}
        unknown = set(filters) - allowed
        if unknown:
            raise ValueError(f"Unsupported OCI limit-value filters: {sorted(unknown)}")
        response = await asyncio.to_thread(
            self._get_limits_client().list_limit_values,
            compartment_id=self.compartment_id, service_name=service_name, **filters
        )
        return self._data(response)

    async def get_resource_availability(self, service_name: str, limit_name: str,
                                        availability_domain: str | None = None):
        kwargs = {}
        if availability_domain:
            kwargs["availability_domain"] = availability_domain
        response = await asyncio.to_thread(
            self._get_limits_client().get_resource_availability,
            service_name=service_name, limit_name=limit_name,
            compartment_id=self.compartment_id, **kwargs
        )
        return self._data(response)

    async def list_job_shapes(self, **filters):
        allowed = {"limit", "page", "sort_by", "sort_order"}
        unknown = set(filters) - allowed
        if unknown:
            raise ValueError(f"Unsupported OCI job-shape filters: {sorted(unknown)}")
        response = await asyncio.to_thread(
            self.client.list_job_shapes, compartment_id=self.compartment_id, **filters
        )
        return self._data(response)

    async def list_jobs(self, **filters):
        allowed = {"id", "display_name", "lifecycle_state", "limit", "page", "sort_by", "sort_order"}
        unknown = set(filters) - allowed
        if unknown:
            raise ValueError(f"Unsupported OCI job filters: {sorted(unknown)}")
        response = await asyncio.to_thread(
            self.client.list_jobs, compartment_id=self.compartment_id, **filters
        )
        return self._data(response)

    async def list_job_runs(self, **filters):
        allowed = {"id", "job_id", "display_name", "lifecycle_state", "limit", "page", "sort_by", "sort_order"}
        unknown = set(filters) - allowed
        if unknown:
            raise ValueError(f"Unsupported OCI job-run filters: {sorted(unknown)}")
        response = await asyncio.to_thread(
            self.client.list_job_runs, compartment_id=self.compartment_id, **filters
        )
        return self._data(response)

    async def discover_capacity(self):
        shapes = await self.list_job_shapes(limit=100)
        offers = []
        for shape in shapes:
            data = shape if isinstance(shape, dict) else getattr(shape, "__dict__", {})
            name = data.get("name") or data.get("shape_name")
            if not name:
                continue
            gpu_count = data.get("gpu_count") or 0
            offers.append(CapacityOffer(
                provider=self.name,
                resource=ResourceKind.GPU if gpu_count else ResourceKind.CPU,
                accelerator=data.get("gpu_description"),
                cpu_cores=float(data["core_count"]) if data.get("core_count") is not None else None,
                memory_gib=float(data["memory_in_gbs"]) if data.get("memory_in_gbs") is not None else None,
                accelerator_memory_gib=None, region=None, available=True,
                observed_at=datetime.now(timezone.utc),
                limitations=("shape_listed_not_capacity_guarantee",),
                cost_per_hour_usd=None,
            ))
        return offers

    async def read_quota(self, resource: ResourceKind):
        return QuotaSnapshot(
            provider=self.name, account_ref=f"oci:{self.compartment_id}",
            resource=resource, limit_hours=None, consumed_hours=None,
            available_hours=None, window_resets_at=None,
            observed_at=datetime.now(timezone.utc), confidence=QuotaConfidence.UNKNOWN,
            source="OCI service limits and shape availability are tenancy/region scoped; no universal GPU-hour quota is inferred.",
        )

    @staticmethod
    def _require_budget(approved: bool, estimate: float | None, ceiling: float | None):
        if approved is not True:
            raise PermissionError("Explicit OCI paid-compute approval is required.")
        if estimate is None or ceiling is None or ceiling <= 0:
            raise ValueError("A live OCI cost estimate and positive max_cost_usd ceiling are required.")
        if float(estimate) < 0 or float(estimate) > ceiling:
            raise ValueError("OCI estimated spend exceeds the approved budget.")

    async def submit(self, workload: WorkloadRequest):
        payload = dict(workload.payload or {})
        self._require_budget(
            payload.pop("paid_compute_approved", False),
            payload.pop("estimated_total_usd", None),
            workload.max_cost_usd,
        )
        job_id = payload.pop("job_id", None)
        job_details = payload.pop("job_details", None)
        job_run_details = payload.pop("job_run_details", None)
        if payload:
            raise ValueError(f"Unsupported OCI job options: {sorted(payload)}")
        if job_details is not None:
            if job_id:
                raise ValueError("Provide job_id or job_details, not both.")
            try:
                import oci
            except ImportError as exc:
                raise RuntimeError("Install oci to create OCI job templates.") from exc
            details = oci.data_science.models.CreateJobDetails(**job_details)
            base_key = workload.idempotency_key or workload.job_id
            created = await asyncio.to_thread(
                self.client.create_job, details,
                opc_retry_token=str(uuid.uuid5(uuid.NAMESPACE_URL, base_key + ":job")),
            )
            job_id = self._data(created).id
        if not job_id:
            raise ValueError("An existing OCI job_id or native job_details is required.")
        if job_run_details is None:
            job_run_details = {"job_id": job_id}
        if job_run_details.get("job_id") != job_id:
            raise ValueError("job_run_details.job_id must match job_id.")
        try:
            import oci
        except ImportError as exc:
            raise RuntimeError("Install oci to create OCI job runs.") from exc
        run_details = oci.data_science.models.CreateJobRunDetails(**job_run_details)
        base_key = workload.idempotency_key or workload.job_id
        response = await asyncio.to_thread(
            self.client.create_job_run, run_details,
            opc_retry_token=str(uuid.uuid5(uuid.NAMESPACE_URL, base_key + ":job-run")),
        )
        run = self._data(response)
        return ExecutionRef(
            provider=self.name, execution_id=str(run.id),
            submitted_at=datetime.now(timezone.utc),
            metadata={"job_id": job_id, "lifecycle_state": getattr(run, "lifecycle_state", None)},
        )

    async def get_job(self, job_id: str):
        return self._data(await asyncio.to_thread(self.client.get_job, job_id))

    async def get_job_run(self, run_id: str):
        return self._data(await asyncio.to_thread(self.client.get_job_run, run_id))

    async def get_status(self, execution_id: str):
        run = await self.get_job_run(execution_id)
        return ExecutionStatus(
            execution_id=execution_id,
            state=str(getattr(run, "lifecycle_state", "UNKNOWN")).lower(),
            message=getattr(run, "lifecycle_details", None),
        )

    async def cancel(self, execution_id: str):
        run = await self.get_job_run(execution_id)
        state = str(getattr(run, "lifecycle_state", "")).upper()
        if state != "IN_PROGRESS":
            return False
        await asyncio.to_thread(self.client.cancel_job_run, execution_id)
        return True

    async def delete_job(self, job_id: str, confirmed: bool = False,
                         delete_related_job_runs: bool = False):
        if not confirmed:
            raise PermissionError("Deleting an OCI job template requires explicit confirmation.")
        return await asyncio.to_thread(
            self.client.delete_job, job_id,
            delete_related_job_runs=delete_related_job_runs,
        )

    async def delete_job_run(self, run_id: str, confirmed: bool = False):
        if not confirmed:
            raise PermissionError("Deleting an OCI job run requires explicit confirmation.")
        return await asyncio.to_thread(self.client.delete_job_run, run_id)

    async def get_logs(self, execution_id: str):
        run = await self.get_job_run(execution_id)
        return {
            "job_id": getattr(run, "job_id", None),
            "job_log_configuration_details": getattr(run, "job_log_configuration_details", None),
            "lifecycle_state": getattr(run, "lifecycle_state", None),
            "message": "Connect OCI Logging using the returned log configuration for full log retrieval.",
        }

    async def collect_outputs(self, execution_id: str):
        run = await self.get_job_run(execution_id)
        return {
            "job_storage_mount_configuration_details":
                getattr(run, "job_storage_mount_configuration_details", None),
        }
