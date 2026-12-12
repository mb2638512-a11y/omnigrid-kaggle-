"""RunPod REST Pod adapter.

Uses the currently published RunPod OpenAPI server (REST v1). RunPod announced
REST v2 public beta separately; do not silently mix the two contracts.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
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
                 base_url: str = "https://rest.runpod.io/v1",
                 cli_path: str = "runpodctl", cli_runner: Any = None):
        if not api_key:
            raise ValueError("A user-authorized RunPod API key is required.")
        self.api_key = api_key
        self.cli_path = cli_path
        self.cli_runner = cli_runner
        self._cli_version: tuple[int, int, int] | None = None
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
            "serverless": ["endpoint list", "create", "get", "update", "delete"],
            "templates": ["list", "create"],
            "network_volumes": ["list", "get", "create", "update", "delete"],
            "container_registry_auth": ["list", "get", "create", "delete"],
            "billing": ["pods", "serverless_endpoints", "network_volumes"],
            "logs": ["pod logs", "serverless worker logs"] + (["requires runpodctl >=2.10.0"] if self.cli_runner or self.cli_path else []),
            "serverless_invocation": ["run", "status", "health"],
            "hardware_catalog": "not exposed by REST v1; REST v2/GraphQL or runpodctl required",
            "quota": "account limits not verified by this adapter",
        }

    async def _run_cli(self, args: list[str], timeout: int = 60, check: bool = True):
        env = os.environ.copy()
        env["RUNPOD_API_KEY"] = self.api_key
        if self.cli_runner is not None:
            result = await self.cli_runner(args, env, timeout)
            code = getattr(result, "returncode", 0)
            stdout = getattr(result, "stdout", "") or ""
            stderr = getattr(result, "stderr", "") or ""
        else:
            try:
                process = await asyncio.create_subprocess_exec(
                    self.cli_path, *args, env=env,
                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
                )
            except FileNotFoundError as exc:
                raise RuntimeError("runpodctl is not installed; install version 2.10.0+ for logs and Serverless controls.") from exc
            try:
                out, err = await asyncio.wait_for(process.communicate(), timeout=timeout)
            except asyncio.TimeoutError:
                process.kill()
                await process.wait()
                raise TimeoutError(f"runpodctl command exceeded {timeout} seconds.")
            code = process.returncode
            stdout = out.decode("utf-8", errors="replace")
            stderr = err.decode("utf-8", errors="replace")
        if check and code != 0:
            raise RuntimeError(f"runpodctl failed ({code}): {(stderr or stdout)[:1600]}")
        return {"returncode": code, "stdout": stdout, "stderr": stderr}

    @staticmethod
    def _json_lines(raw: str):
        rows = []
        for line in raw.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError:
                rows.append({"raw": line})
        return rows

    async def validate_cli_version(self):
        result = await self._run_cli(["version"], timeout=20)
        match = re.search(r"v?(\d+)\.(\d+)\.(\d+)", result["stdout"] + result["stderr"])
        if not match:
            raise RuntimeError("Could not determine runpodctl version.")
        version = tuple(int(part) for part in match.groups())
        if version < (2, 10, 0):
            raise RuntimeError("runpodctl 2.10.0 or newer is required for RunPod logs and Serverless controls.")
        self._cli_version = version
        return {"version": ".".join(map(str, version))}

    async def _ensure_cli(self):
        if self._cli_version is None:
            await self.validate_cli_version()

    async def get_pod_logs(self, pod_id: str, tail: int = 100, source: str = "both",
                           since: str | None = None, follow: bool = False,
                           max_wait: str = "5s", timeout: int = 60):
        await self._ensure_cli()
        if not 0 <= tail <= 5000:
            raise ValueError("RunPod log tail must be between 0 and 5000.")
        if source not in {"container", "system", "both"}:
            raise ValueError("source must be container, system or both.")
        args = ["pod", "logs", pod_id, "--source", source]
        args.extend(["--since", since] if since else ["--tail", str(tail)])
        if follow:
            args.append("--follow")
        else:
            args.extend(["--max-wait", max_wait])
        result = await self._run_cli(args, timeout=timeout)
        return self._json_lines(result["stdout"])

    async def get_serverless_logs(self, endpoint_id: str, worker_id: str | None = None,
                                  tail: int = 100, since: str | None = None,
                                  follow: bool = False, timeout: int = 60):
        await self._ensure_cli()
        if not 0 <= tail <= 5000:
            raise ValueError("RunPod log tail must be between 0 and 5000.")
        args = ["serverless", "logs", endpoint_id]
        if worker_id:
            args.extend(["--worker", worker_id])
        args.extend(["--since", since] if since else ["--tail", str(tail)])
        if follow:
            args.append("--follow")
        result = await self._run_cli(args, timeout=timeout)
        return self._json_lines(result["stdout"])

    async def get_serverless_health(self, endpoint_id: str):
        await self._ensure_cli()
        result = await self._run_cli(["serverless", "health", endpoint_id], timeout=60)
        try:
            return json.loads(result["stdout"])
        except json.JSONDecodeError:
            return {"raw": result["stdout"]}

    async def run_serverless(self, endpoint_id: str, payload: dict[str, Any],
                             wait: str | None = None, timeout: int = 360,
                             paid_compute_approved: bool = False,
                             estimated_total_usd: float | None = None,
                             max_cost_usd: float | None = None):
        await self._ensure_cli()
        self._require_spend_approval(paid_compute_approved, estimated_total_usd, max_cost_usd)
        if not isinstance(payload, dict):
            raise ValueError("RunPod Serverless payload must be a JSON object.")
        input_json = json.dumps(payload, separators=(",", ":"))
        if len(input_json.encode("utf-8")) > 10 * 1024 * 1024:
            raise ValueError("RunPod Serverless CLI input must not exceed 10MB.")
        args = ["serverless", "run", endpoint_id, "--input", input_json]
        args.extend(["--no-wait"] if wait is None else ["--wait", wait])
        result = await self._run_cli(args, timeout=timeout, check=False)
        try:
            output = json.loads(result["stdout"])
        except json.JSONDecodeError:
            output = {"raw": result["stdout"]}
        return {"returncode": result["returncode"], "result": output,
                "stderr": result["stderr"], "submitted": result["returncode"] == 0}

    async def get_serverless_job_status(self, endpoint_id: str, job_id: str,
                                        wait: str | None = None, timeout: int = 360):
        await self._ensure_cli()
        args = ["serverless", "status", endpoint_id, job_id]
        if wait:
            args.extend(["--wait", wait])
        result = await self._run_cli(args, timeout=timeout, check=False)
        try:
            output = json.loads(result["stdout"])
        except json.JSONDecodeError:
            output = {"raw": result["stdout"]}
        return {"returncode": result["returncode"], "result": output,
                "stderr": result["stderr"]}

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

    @staticmethod
    def _require_spend_approval(approved: bool, estimated_total_usd: float | None,
                                max_cost_usd: float | None):
        if approved is not True:
            raise PermissionError("Explicit paid-compute approval is required.")
        if estimated_total_usd is None or max_cost_usd is None or max_cost_usd <= 0:
            raise ValueError("A live cost estimate and positive max_cost_usd ceiling are required.")
        if float(estimated_total_usd) < 0 or float(estimated_total_usd) > max_cost_usd:
            raise ValueError("Estimated spend exceeds the approved max_cost_usd ceiling.")

    async def start_pod(self, pod_id: str, *, paid_compute_approved: bool = False,
                        estimated_total_usd: float | None = None,
                        max_cost_usd: float | None = None):
        self._require_spend_approval(paid_compute_approved, estimated_total_usd, max_cost_usd)
        return await self._request("POST", f"/pods/{pod_id}/start")

    async def stop_pod(self, pod_id: str):
        return await self._request("POST", f"/pods/{pod_id}/stop")

    async def restart_pod(self, pod_id: str, *, paid_compute_approved: bool = False,
                          estimated_total_usd: float | None = None,
                          max_cost_usd: float | None = None):
        self._require_spend_approval(paid_compute_approved, estimated_total_usd, max_cost_usd)
        return await self._request("POST", f"/pods/{pod_id}/restart")

    async def reset_pod(self, pod_id: str, confirmed: bool = False):
        if not confirmed:
            raise PermissionError("Resetting a Pod may disrupt workloads; explicit confirmation required.")
        return await self._request("POST", f"/pods/{pod_id}/reset")

    async def update_pod(self, pod_id: str, changes: dict[str, Any], *,
                         paid_compute_approved: bool = False,
                         estimated_total_usd: float | None = None,
                         max_cost_usd: float | None = None):
        self._require_spend_approval(paid_compute_approved, estimated_total_usd, max_cost_usd)
        return await self._request("PATCH", f"/pods/{pod_id}", json=changes)

    async def delete_pod(self, pod_id: str, confirmed: bool = False):
        if not confirmed:
            raise PermissionError("Deleting a RunPod Pod requires explicit confirmation.")
        return await self._request("DELETE", f"/pods/{pod_id}")

    async def list_endpoints(self, include_template: bool = False, include_workers: bool = False):
        return await self._request("GET", "/endpoints", params={
            "includeTemplate": include_template, "includeWorkers": include_workers
        })

    async def get_endpoint(self, endpoint_id: str, include_template: bool = False,
                          include_workers: bool = False):
        return await self._request("GET", f"/endpoints/{endpoint_id}", params={
            "includeTemplate": include_template, "includeWorkers": include_workers
        })

    async def create_endpoint(self, endpoint_input: dict[str, Any], *,
                              paid_compute_approved: bool = False,
                              estimated_total_usd: float | None = None,
                              max_cost_usd: float | None = None):
        self._require_spend_approval(paid_compute_approved, estimated_total_usd, max_cost_usd)
        if not isinstance(endpoint_input, dict) or not endpoint_input:
            raise ValueError("EndpointCreateInput must be a non-empty object.")
        return await self._request("POST", "/endpoints", json=endpoint_input)

    async def update_endpoint(self, endpoint_id: str, changes: dict[str, Any], *,
                              paid_compute_approved: bool = False,
                              estimated_total_usd: float | None = None,
                              max_cost_usd: float | None = None):
        self._require_spend_approval(paid_compute_approved, estimated_total_usd, max_cost_usd)
        if not isinstance(changes, dict) or not changes:
            raise ValueError("EndpointUpdateInput must be a non-empty object.")
        return await self._request("PATCH", f"/endpoints/{endpoint_id}", json=changes)

    async def delete_endpoint(self, endpoint_id: str, confirmed: bool = False):
        if not confirmed:
            raise PermissionError("Deleting a Serverless endpoint requires explicit confirmation.")
        return await self._request("DELETE", f"/endpoints/{endpoint_id}")

    async def list_templates(self, include_endpoint_bound_templates: bool = False):
        return await self._request("GET", "/templates", params={
            "includeEndpointBoundTemplates": include_endpoint_bound_templates
        })

    async def create_template(self, template_input: dict[str, Any]):
        if not isinstance(template_input, dict) or not template_input:
            raise ValueError("TemplateCreateInput must be a non-empty object.")
        return await self._request("POST", "/templates", json=template_input)

    async def list_network_volumes(self):
        return await self._request("GET", "/networkvolumes")

    async def get_network_volume(self, volume_id: str):
        return await self._request("GET", f"/networkvolumes/{volume_id}")

    async def create_network_volume(self, volume_input: dict[str, Any], *,
                                    paid_compute_approved: bool = False,
                                    estimated_total_usd: float | None = None,
                                    max_cost_usd: float | None = None):
        self._require_spend_approval(paid_compute_approved, estimated_total_usd, max_cost_usd)
        if not isinstance(volume_input, dict) or not {"name", "size", "dataCenterId"} <= set(volume_input):
            raise ValueError("NetworkVolumeCreateInput requires name, size and dataCenterId.")
        size = int(volume_input["size"])
        if not 1 <= size <= 4000:
            raise ValueError("RunPod network volume size must be between 1 and 4000 GB.")
        return await self._request("POST", "/networkvolumes", json=volume_input)

    async def update_network_volume(self, volume_id: str, changes: dict[str, Any], *,
                                    paid_compute_approved: bool = False,
                                    estimated_total_usd: float | None = None,
                                    max_cost_usd: float | None = None):
        self._require_spend_approval(paid_compute_approved, estimated_total_usd, max_cost_usd)
        if not isinstance(changes, dict) or not changes:
            raise ValueError("NetworkVolumeUpdateInput must be a non-empty object.")
        return await self._request("PATCH", f"/networkvolumes/{volume_id}", json=changes)

    async def delete_network_volume(self, volume_id: str, confirmed: bool = False):
        if not confirmed:
            raise PermissionError("Deleting a network volume permanently deletes its stored data.")
        return await self._request("DELETE", f"/networkvolumes/{volume_id}")

    async def list_registry_auths(self):
        return await self._request("GET", "/containerregistryauth")

    async def get_registry_auth(self, auth_id: str):
        return await self._request("GET", f"/containerregistryauth/{auth_id}")

    async def create_registry_auth(self, auth_input: dict[str, Any]):
        if not isinstance(auth_input, dict) or not auth_input:
            raise ValueError("ContainerRegistryAuthCreateInput must be a non-empty object.")
        # Secret fields are sent directly to RunPod; never persist or log this body.
        return await self._request("POST", "/containerregistryauth", json=auth_input)

    async def delete_registry_auth(self, auth_id: str, confirmed: bool = False):
        if not confirmed:
            raise PermissionError("Deleting a container registry credential requires confirmation.")
        return await self._request("DELETE", f"/containerregistryauth/{auth_id}")

    async def get_pod_billing(self, **filters):
        allowed = {"bucketSize", "endTime", "gpuTypeId", "grouping", "podId", "startTime"}
        unknown = set(filters) - allowed
        if unknown:
            raise ValueError(f"Unsupported Pod billing filters: {sorted(unknown)}")
        return await self._request("GET", "/billing/pods", params=filters)

    async def get_endpoint_billing(self, **filters):
        allowed = {"bucketSize", "dataCenterId", "endpointId", "endTime", "gpuTypeId",
                   "grouping", "imageName", "startTime", "templateId"}
        unknown = set(filters) - allowed
        if unknown:
            raise ValueError(f"Unsupported endpoint billing filters: {sorted(unknown)}")
        return await self._request("GET", "/billing/endpoints", params=filters)

    async def get_network_volume_billing(self, **filters):
        allowed = {"bucketSize", "endTime", "startTime"}
        unknown = set(filters) - allowed
        if unknown:
            raise ValueError(f"Unsupported network-volume billing filters: {sorted(unknown)}")
        return await self._request("GET", "/billing/networkvolumes", params=filters)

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
