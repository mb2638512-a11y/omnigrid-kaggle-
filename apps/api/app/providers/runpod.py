"""RunPod REST Pod adapter.

Uses the currently published RunPod OpenAPI server (REST v1). RunPod announced
REST v2 public beta separately; do not silently mix the two contracts.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

import httpx

from .base import (
    CapacityOffer, ExecutionRef, ExecutionStatus, QuotaConfidence,
    QuotaSnapshot, ResourceKind, WorkloadRequest,
)


class RunPodProvider:
    name = "runpod"

    def __init__(self, api_key: str, client: httpx.AsyncClient | None = None,
                 base_url: str = "https://rest.runpod.io/v1"):
        if not api_key:
            raise ValueError("A user-authorized RunPod API key is required.")
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.client = client or httpx.AsyncClient(
            base_url=self.base_url,
            headers={"Authorization": f"Bearer {api_key}", "Accept": "application/json"},
            timeout=httpx.Timeout(30.0, connect=10.0),
        )
        self._owns_client = client is None

    async def close(self):
        if self._owns_client:
            await self.client.aclose()

    async def _request(self, method: str, path: str, **kwargs):
        response = await self.client.request(method, path, **kwargs)
        if response.status_code >= 400:
            raise RuntimeError(f"RunPod API {response.status_code}: {response.text[:1200]}")
        if response.status_code == 204 or not response.content:
            return {}
        return response.json()

    async def capabilities(self):
        return {
            "api_version": "rest-v1-openapi",
            "pods": ["create", "list", "get", "update", "start", "stop", "restart", "reset", "delete"],
            "serverless": "separate endpoint API; adapter expansion pending",
            "templates": "separate API resource; adapter expansion pending",
            "network_volumes": "separate API resource; adapter expansion pending",
            "billing": "separate API resource; adapter expansion pending",
            "hardware_catalog": "not exposed by this Pod adapter",
            "quota": "account limits not verified by this adapter",
        }

    async def list_pods(self, **filters):
        allowed = {
            "computeType", "cpuFlavorId", "dataCenterId", "desiredStatus",
            "endpointId", "gpuTypeId", "id", "imageName", "includeMachine",
            "includeNetworkVolume", "includeSavingsPlans", "includeTemplate",
            "includeWorkers", "name", "networkVolumeId", "templateId",
        }
        unknown = set(filters) - allowed
        if unknown:
            raise ValueError(f"Unsupported RunPod Pod filters: {sorted(unknown)}")
        return await self._request("GET", "/pods", params=filters)

    async def get_pod(self, pod_id: str, **include):
        return await self._request("GET", f"/pods/{pod_id}", params=include)

    async def start_pod(self, pod_id: str):
        return await self._request("POST", f"/pods/{pod_id}/start")

    async def stop_pod(self, pod_id: str):
        return await self._request("POST", f"/pods/{pod_id}/stop")

    async def restart_pod(self, pod_id: str):
        return await self._request("POST", f"/pods/{pod_id}/restart")

    async def reset_pod(self, pod_id: str):
        return await self._request("POST", f"/pods/{pod_id}/reset")

    async def update_pod(self, pod_id: str, changes: dict[str, Any]):
        return await self._request("PATCH", f"/pods/{pod_id}", json=changes)

    async def delete_pod(self, pod_id: str, confirmed: bool = False):
        if not confirmed:
            raise PermissionError("Deleting a RunPod Pod requires explicit confirmation.")
        return await self._request("DELETE", f"/pods/{pod_id}")

    async def discover_capacity(self):
        return []

    async def read_quota(self, resource: ResourceKind):
        return QuotaSnapshot(
            provider=self.name, account_ref="connected-runpod-account",
            resource=resource, limit_hours=None, consumed_hours=None,
            available_hours=None, window_resets_at=None,
            observed_at=datetime.now(timezone.utc), confidence=QuotaConfidence.UNKNOWN,
            source="RunPod account quota is not exposed by this Pod adapter; use account tier and billing surfaces.",
        )

    async def submit(self, workload: WorkloadRequest):
        payload = dict(workload.payload or {})
        if payload.pop("paid_compute_approved", False) is not True:
            raise PermissionError("Explicit paid-compute approval is required.")
        if workload.max_cost_usd is None or workload.max_cost_usd <= 0:
            raise ValueError("A positive max_cost_usd budget is required.")
        estimate = payload.pop("estimated_total_usd", None)
        if estimate is None or float(estimate) > workload.max_cost_usd:
            raise ValueError("A provider-side cost estimate within max_cost_usd is required.")
        pod_create = payload.pop("pod_create", None)
        if not isinstance(pod_create, dict) or not pod_create:
            raise ValueError("payload.pod_create must contain the native RunPod PodCreateInput.")
        if payload:
            raise ValueError(f"Unknown RunPod submit options: {sorted(payload)}")
        pod = await self._request("POST", "/pods", json=pod_create)
        pod_id = pod.get("id") or pod.get("podId")
        if not pod_id:
            raise RuntimeError("RunPod created response did not contain a Pod ID.")
        return ExecutionRef(
            provider=self.name, execution_id=str(pod_id),
            submitted_at=datetime.now(timezone.utc),
            metadata={"resource_kind": "pod", "estimated_total_usd": float(estimate)},
        )

    async def get_status(self, execution_id: str):
        pod = await self.get_pod(execution_id, includeMachine=True, includeNetworkVolume=True)
        state = pod.get("desiredStatus") or pod.get("runtime", {}).get("status") or "unknown"
        return ExecutionStatus(execution_id=execution_id, state=str(state).lower(),
                               message=pod.get("lastStatusChange"))

    async def get_logs(self, execution_id: str):
        raise NotImplementedError("Pod logs require connecting to the Pod's exposed terminal/log endpoint.")

    async def cancel(self, execution_id: str):
        # Stop is reversible and does not destroy the Pod. It is not a delete/terminate operation.
        await self.stop_pod(execution_id)
        return True

    async def collect_outputs(self, execution_id: str):
        return []
