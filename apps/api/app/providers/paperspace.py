"""Paperspace Machines REST adapter (DigitalOcean API reference, v1)."""
from __future__ import annotations

from datetime import datetime, timezone
from urllib.parse import quote
from typing import Any

import httpx

from .base import (
    CapacityOffer, ExecutionRef, ExecutionStatus, QuotaConfidence,
    QuotaSnapshot, ResourceKind, WorkloadRequest,
)


class PaperspaceProvider:
    name = "paperspace"
    BASE_URL = "https://api.paperspace.com/v1"

    def __init__(self, api_token: str, client: httpx.AsyncClient | None = None):
        if not api_token:
            raise ValueError("Paperspace API token is required.")
        self.api_token = api_token
        self._owns_client = client is None
        self.client = client or httpx.AsyncClient(
            base_url=self.BASE_URL,
            headers={"Authorization": f"Bearer {api_token}", "Accept": "application/json"},
            timeout=httpx.Timeout(60.0, connect=15.0),
        )
        self._owned_machines: set[str] = set()

    async def close(self):
        if self._owns_client:
            await self.client.aclose()

    async def _request(self, method: str, path: str, **kwargs):
        response = await self.client.request(method, path, **kwargs)
        if response.status_code >= 400:
            raise RuntimeError(f"Paperspace API {response.status_code}: {response.text[:1200]}")
        if response.status_code in {202, 204} or not response.content:
            return {"status_code": response.status_code}
        return response.json()

    async def capabilities(self):
        return {
            "machines": ["create", "list", "get", "update", "start", "stop", "restart", "delete"],
            "machine_events": ["list", "get"],
            "availability": ["machine_availability_by_region_and_type"],
            "templates": ["list_os_templates", "list_custom_templates"],
            "accessors": ["list", "add", "get", "delete"],
            "desktop": ["get_desktop_settings"],
            "limits": "machine auto-shutdown is configured in hours; account quota is not exposed by this adapter",
            "billing": "machine usageRate and storageRate; storage can continue billing while machine is off",
            "regions": ["ny2", "ca1", "ams1"],
        }

    async def list_machines(self, **filters):
        allowed = {"after", "limit", "orderBy", "order", "name", "region", "agentType", "machineType"}
        unknown = set(filters) - allowed
        if unknown:
            raise ValueError(f"Unsupported Paperspace machine filters: {sorted(unknown)}")
        params = dict(filters)
        if "limit" in params:
            params["limit"] = min(max(int(params["limit"]), 1), 120)
        return await self._request("GET", "/machines", params=params)

    async def get_machine(self, machine_id: str):
        return await self._request("GET", f"/machines/{quote(machine_id, safe='')}")

    async def list_machine_events(self, **filters):
        allowed = {"after", "limit", "orderBy", "order", "machineId"}
        unknown = set(filters) - allowed
        if unknown:
            raise ValueError(f"Unsupported Paperspace event filters: {sorted(unknown)}")
        params = dict(filters)
        if "limit" in params:
            params["limit"] = min(max(int(params["limit"]), 1), 120)
        return await self._request("GET", "/machine-events", params=params)

    async def get_machine_event(self, event_id: str):
        return await self._request("GET", f"/machine-events/{quote(event_id, safe='')}")

    async def list_os_templates(self, **filters):
        allowed = {"after", "limit", "orderBy", "order", "name"}
        unknown = set(filters) - allowed
        if unknown:
            raise ValueError(f"Unsupported Paperspace OS template filters: {sorted(unknown)}")
        return await self._request("GET", "/os-templates", params=filters)

    async def list_custom_templates(self, **filters):
        allowed = {"after", "limit", "orderBy", "order", "name"}
        unknown = set(filters) - allowed
        if unknown:
            raise ValueError(f"Unsupported Paperspace custom template filters: {sorted(unknown)}")
        return await self._request("GET", "/templates", params=filters)

    async def get_machine_availability(self, machine_type: str, region: str):
        if region not in {"ny2", "ca1", "ams1"}:
            raise ValueError("Paperspace region must be ny2, ca1 or ams1.")
        return await self._request(
            "GET", "/machine-availability",
            params={"machineType": machine_type, "region": region},
        )

    async def discover_capacity(self):
        # Machine types are template-scoped; query availability for each chosen type/region.
        return []

    async def read_quota(self, resource: ResourceKind):
        return QuotaSnapshot(
            provider=self.name, account_ref="paperspace-account",
            resource=resource, limit_hours=None, consumed_hours=None,
            available_hours=None, window_resets_at=None,
            observed_at=datetime.now(timezone.utc), confidence=QuotaConfidence.UNKNOWN,
            source="Paperspace machine availability is queried per machine type/region; this API surface does not expose a universal account GPU-hour quota.",
        )

    @staticmethod
    def _require_budget(approved: bool, estimate: float | None, ceiling: float | None):
        if approved is not True:
            raise PermissionError("Explicit Paperspace paid-compute approval is required.")
        if estimate is None or ceiling is None or ceiling <= 0:
            raise ValueError("A live Paperspace price estimate and positive max_cost_usd ceiling are required.")
        if float(estimate) < 0 or float(estimate) > ceiling:
            raise ValueError("Paperspace estimated spend exceeds the approved budget.")

    async def submit(self, workload: WorkloadRequest):
        payload = dict(workload.payload or {})
        body = payload.pop("machine_body", None)
        approved = payload.pop("paid_compute_approved", False)
        estimate = payload.pop("estimated_total_usd", None)
        if payload:
            raise ValueError(f"Unsupported Paperspace machine options: {sorted(payload)}")
        self._require_budget(approved, estimate, workload.max_cost_usd)
        if not isinstance(body, dict):
            raise ValueError("machine_body must be a native Paperspace create-machine JSON object.")
        required = {"machineType", "name", "region", "templateId", "diskSize"}
        missing = required - set(body)
        if missing:
            raise ValueError(f"Paperspace machine_body is missing required fields: {sorted(missing)}")
        if body["region"] not in {"ny2", "ca1", "ams1"}:
            raise ValueError("Unsupported Paperspace region.")
        if workload.max_runtime_minutes is None or workload.max_runtime_minutes <= 0:
            raise ValueError("A finite max_runtime_minutes is required.")
        body = dict(body)
        body["startOnCreate"] = True
        body["autoShutdownEnabled"] = True
        body["autoShutdownForce"] = True
        body["autoShutdownTimeout"] = workload.max_runtime_minutes / 60.0
        result = await self._request("POST", "/machines", json=body)
        machine = result.get("data", result)
        machine_id = machine.get("id")
        if not machine_id:
            raise RuntimeError("Paperspace create-machine response did not include machine id.")
        self._owned_machines.add(str(machine_id))
        event = result.get("event", {})
        return ExecutionRef(
            provider=self.name, execution_id=str(machine_id),
            submitted_at=datetime.now(timezone.utc),
            metadata={"state": machine.get("state"), "event_id": event.get("id"),
                      "usage_rate": machine.get("usageRate"), "storage_rate": machine.get("storageRate"),
                      "auto_shutdown_hours": body["autoShutdownTimeout"]},
        )

    async def update_machine(self, machine_id: str, changes: dict[str, Any],
                             paid_compute_approved: bool = False,
                             estimated_total_usd: float | None = None,
                             max_cost_usd: float | None = None):
        self._require_budget(paid_compute_approved, estimated_total_usd, max_cost_usd)
        allowed = {
            "autoShutdownEnabled", "autoShutdownForce", "autoShutdownTimeout",
            "autoSnapshotEnabled", "autoSnapshotFrequency", "autoSnapshotSaveCount",
            "diskSize", "machineType", "name", "networkId", "publicIpType",
            "restorePointEnabled", "restorePointFrequency", "restorePointSnapshotId",
        }
        unknown = set(changes) - allowed
        if unknown:
            raise ValueError(f"Unsupported Paperspace machine update fields: {sorted(unknown)}")
        return await self._request("PUT", f"/machines/{quote(machine_id, safe='')}", json=changes)

    async def start_machine(self, machine_id: str, paid_compute_approved: bool = False,
                            estimated_total_usd: float | None = None,
                            max_cost_usd: float | None = None):
        self._require_budget(paid_compute_approved, estimated_total_usd, max_cost_usd)
        return await self._request("PATCH", f"/machines/{quote(machine_id, safe='')}/start")

    async def stop_machine(self, machine_id: str):
        return await self._request("PATCH", f"/machines/{quote(machine_id, safe='')}/stop")

    async def restart_machine(self, machine_id: str, paid_compute_approved: bool = False,
                              estimated_total_usd: float | None = None,
                              max_cost_usd: float | None = None):
        self._require_budget(paid_compute_approved, estimated_total_usd, max_cost_usd)
        return await self._request("PATCH", f"/machines/{quote(machine_id, safe='')}/restart")

    async def delete_machine(self, machine_id: str, confirmed: bool = False,
                             user_requested: bool = False):
        if not confirmed:
            raise PermissionError("Deleting a Paperspace machine requires explicit confirmation.")
        if machine_id not in self._owned_machines and not user_requested:
            raise PermissionError("OMNIGRID may delete only machines it created unless the user explicitly requests deletion.")
        result = await self._request("DELETE", f"/machines/{quote(machine_id, safe='')}")
        self._owned_machines.discard(machine_id)
        return result

    async def list_accessors(self, machine_id: str):
        return await self._request("GET", f"/machines/{quote(machine_id, safe='')}/accessors")

    async def add_accessor(self, machine_id: str, user_id: str):
        if not user_id:
            raise ValueError("user_id is required.")
        return await self._request("POST", f"/machines/{quote(machine_id, safe='')}/accessors",
                                   json={"userId": user_id})

    async def get_accessor(self, machine_id: str, user_id: str):
        return await self._request(
            "GET", f"/machines/{quote(machine_id, safe='')}/accessors/{quote(user_id, safe='')}"
        )

    async def delete_accessor(self, machine_id: str, user_id: str, confirmed: bool = False):
        if not confirmed:
            raise PermissionError("Removing a Paperspace machine accessor requires confirmation.")
        return await self._request(
            "DELETE", f"/machines/{quote(machine_id, safe='')}/accessors/{quote(user_id, safe='')}"
        )

    async def get_desktop_settings(self, machine_id: str):
        return await self._request("GET", f"/machines/{quote(machine_id, safe='')}/desktop")

    async def get_status(self, execution_id: str):
        result = await self.get_machine(execution_id)
        machine = result.get("data", result)
        return ExecutionStatus(
            execution_id=execution_id, state=str(machine.get("state", "unknown")).lower(),
            message=f"usageRate={machine.get('usageRate')}; storageRate={machine.get('storageRate')}",
        )

    async def get_events(self, execution_id: str):
        return await self.list_machine_events(machineId=execution_id, limit=120)

    async def get_logs(self, execution_id: str):
        return {"message": "Paperspace Machines API does not expose generic container or console logs. Use machine access/desktop settings or SSH."}

    async def cancel(self, execution_id: str):
        await self.stop_machine(execution_id)
        return True

    async def collect_outputs(self, execution_id: str):
        return []
