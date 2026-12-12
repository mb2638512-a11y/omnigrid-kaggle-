"""Lambda Cloud API v1 adapter."""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from urllib.parse import quote
from typing import Any

import httpx

from .base import (
    CapacityOffer, ExecutionRef, ExecutionStatus, QuotaConfidence,
    QuotaSnapshot, ResourceKind, WorkloadRequest,
)


class LambdaCloudProvider:
    name = "lambda_cloud"
    BASE_URL = "https://cloud.lambda.com/api/v1"

    def __init__(self, api_key: str, client: httpx.AsyncClient | None = None):
        if not api_key:
            raise ValueError("Lambda Cloud API key is required.")
        self.api_key = api_key
        self._owns_client = client is None
        self.client = client or httpx.AsyncClient(
            base_url=self.BASE_URL,
            headers={"Authorization": f"Bearer {api_key}", "Accept": "application/json"},
            timeout=httpx.Timeout(60.0, connect=15.0),
        )
        self._owned_instances: set[str] = set()
        self._owned_filesystems: set[str] = set()

    async def close(self):
        if self._owns_client:
            await self.client.aclose()

    async def _request(self, method: str, path: str, **kwargs):
        response = await self.client.request(method, path, **kwargs)
        if response.status_code >= 400:
            retry_after = response.headers.get("Retry-After")
            raise RuntimeError(
                f"Lambda Cloud API {response.status_code} (Retry-After={retry_after}): {response.text[:1200]}"
            )
        if response.status_code in {202, 204} or not response.content:
            return {"status_code": response.status_code}
        return response.json()

    async def capabilities(self):
        return {
            "compute": ["instance_types", "regional_capacity", "launch", "list", "get", "restart", "terminate"],
            "images": ["list"],
            "ssh_keys": ["list"],
            "filesystems": ["list", "create", "delete"],
            "firewalls": ["list_rules", "replace_rules", "list_rulesets", "create_ruleset", "get_ruleset", "update_ruleset", "delete_ruleset"],
            "account": ["get_account", "get_identity", "list_workspaces", "audit_events"],
            "quota": "API exposes live regional instance capacity and explicit quota-exceeded errors; no universal GPU-hour balance",
            "timeout": "instances do not have native job timeout; OMNIGRID must terminate at workload deadline",
            "stop": "no stop/suspend API; terminate ends the instance",
        }

    async def get_account(self):
        return await self._request("GET", "/account")

    async def get_identity(self):
        return await self._request("GET", "/identity")

    async def list_audit_events(self, **filters):
        allowed = {"start", "end", "page_token", "resource_type"}
        unknown = set(filters) - allowed
        if unknown:
            raise ValueError(f"Unsupported Lambda audit-event filters: {sorted(unknown)}")
        return await self._request("GET", "/audit-events", params=filters)

    async def list_workspaces(self, **filters):
        allowed = {"view", "page_size", "page_token"}
        unknown = set(filters) - allowed
        if unknown:
            raise ValueError(f"Unsupported Lambda workspace filters: {sorted(unknown)}")
        return await self._request("GET", "/workspaces", params=filters)

    async def list_instance_types(self, workspace_id: str | None = None):
        params = {"workspace_id": workspace_id} if workspace_id else {}
        return await self._request("GET", "/instance-types", params=params)

    async def list_instances(self, page_size: int | None = None, page_token: str | None = None,
                             cluster_id: str | None = None, workspace_id: str | None = None):
        params = {}
        if page_size is not None:
            params["page_size"] = min(max(int(page_size), 1), 100)
        if page_token:
            params["page_token"] = page_token
        if cluster_id:
            params["cluster_id"] = cluster_id
        if workspace_id:
            params["workspace_id"] = workspace_id
        result = await self._request("GET", "/instances", params=params)
        result["data"] = [self._redact_instance(x) for x in result.get("data", [])]
        return result

    async def get_instance(self, instance_id: str):
        result = await self._request("GET", f"/instances/{quote(instance_id, safe='')}")
        if "data" in result:
            result["data"] = self._redact_instance(result["data"])
        return result

    @staticmethod
    def _redact_instance(instance: dict[str, Any]):
        result = dict(instance)
        result.pop("jupyter_token", None)
        url = result.get("jupyter_url")
        if isinstance(url, str):
            result["jupyter_url"] = url.split("?", 1)[0]
        return result

    async def get_jupyter_access(self, instance_id: str):
        # Deliberately separate: only call when the user explicitly asks for the private Jupyter credential.
        result = await self._request("GET", f"/instances/{quote(instance_id, safe='')}")
        instance = result.get("data", result)
        return {"jupyter_url": instance.get("jupyter_url"),
                "jupyter_token": instance.get("jupyter_token")}

    async def list_images(self, workspace_id: str | None = None):
        params = {"workspace_id": workspace_id} if workspace_id else {}
        return await self._request("GET", "/images", params=params)

    async def list_ssh_keys(self, workspace_id: str | None = None):
        params = {"workspace_id": workspace_id} if workspace_id else {}
        return await self._request("GET", "/ssh-keys", params=params)

    async def list_filesystems(self, workspace_id: str | None = None):
        params = {"workspace_id": workspace_id} if workspace_id else {}
        return await self._request("GET", "/filesystems", params=params)

    async def create_filesystem(self, name: str, region: str,
                                paid_compute_approved: bool = False,
                                estimated_total_usd: float | None = None,
                                max_cost_usd: float | None = None,
                                workspace_id: str | None = None):
        self._require_budget(paid_compute_approved, estimated_total_usd, max_cost_usd)
        if not re.fullmatch(r"[A-Za-z]+[0-9A-Za-z-]{0,59}", name):
            raise ValueError("Lambda filesystem name must match the documented naming rule.")
        body = {"name": name, "region": region}
        if workspace_id:
            body["workspace_id"] = workspace_id
        result = await self._request("POST", "/filesystems", json=body)
        filesystem = result.get("data", result)
        if filesystem.get("id"):
            self._owned_filesystems.add(filesystem["id"])
        return result

    async def delete_filesystem(self, filesystem_id: str, confirmed: bool = False,
                                user_requested: bool = False):
        if not confirmed:
            raise PermissionError("Deleting a Lambda filesystem permanently removes persistent data.")
        if filesystem_id not in self._owned_filesystems and not user_requested:
            raise PermissionError("OMNIGRID may delete only filesystems it created unless the user explicitly requests deletion.")
        return await self._request("DELETE", f"/filesystems/{quote(filesystem_id, safe='')}")

    async def list_firewall_rules(self):
        return await self._request("GET", "/firewall-rules")

    async def replace_firewall_rules(self, rules: list[dict[str, Any]], confirmed: bool = False):
        if not confirmed:
            raise PermissionError("Replacing Lambda firewall rules overwrites the account's active inbound rules.")
        if not isinstance(rules, list):
            raise ValueError("Firewall rules must be a list.")
        return await self._request("PUT", "/firewall-rules", json={"data": rules})

    async def list_firewall_rulesets(self, workspace_id: str | None = None):
        params = {"workspace_id": workspace_id} if workspace_id else {}
        return await self._request("GET", "/firewall-rulesets", params=params)

    async def create_firewall_ruleset(self, body: dict[str, Any]):
        if not isinstance(body, dict) or not body.get("name") or not body.get("region"):
            raise ValueError("Firewall ruleset body requires name and region.")
        return await self._request("POST", "/firewall-rulesets", json=body)

    async def get_firewall_ruleset(self, ruleset_id: str):
        return await self._request("GET", f"/firewall-rulesets/{quote(ruleset_id, safe='')}")

    async def update_firewall_ruleset(self, ruleset_id: str, body: dict[str, Any]):
        return await self._request("PUT", f"/firewall-rulesets/{quote(ruleset_id, safe='')}", json=body)

    async def delete_firewall_ruleset(self, ruleset_id: str, confirmed: bool = False):
        if not confirmed:
            raise PermissionError("Deleting a Lambda firewall ruleset requires confirmation.")
        return await self._request("DELETE", f"/firewall-rulesets/{quote(ruleset_id, safe='')}")

    async def discover_capacity(self, workspace_id: str | None = None):
        result = await self.list_instance_types(workspace_id=workspace_id)
        offers = []
        for type_name, record in result.get("data", {}).items():
            instance_type = record.get("instance_type", {})
            specs = instance_type.get("specs", {})
            for region in record.get("regions_with_capacity_available", []):
                offers.append(CapacityOffer(
                    provider=self.name, resource=ResourceKind.GPU,
                    accelerator=instance_type.get("gpu_description"),
                    cpu_cores=float(specs["vcpus"]) if specs.get("vcpus") is not None else None,
                    memory_gib=float(specs["memory_gib"]) if specs.get("memory_gib") is not None else None,
                    accelerator_memory_gib=None, region=region.get("name"),
                    available=True, observed_at=datetime.now(timezone.utc),
                    limitations=(f"instance_type:{type_name}", f"storage_gib:{specs.get('storage_gib')}"),
                    cost_per_hour_usd=float(instance_type.get("price_cents_per_hour", 0)) / 100,
                ))
        return offers

    async def read_quota(self, resource: ResourceKind):
        return QuotaSnapshot(
            provider=self.name, account_ref="lambda-cloud-account",
            resource=resource, limit_hours=None, consumed_hours=None,
            available_hours=None, window_resets_at=None,
            observed_at=datetime.now(timezone.utc), confidence=QuotaConfidence.UNKNOWN,
            source="Lambda API provides per-region live instance-type capacity and explicit quota-exceeded errors, but no GPU-hour quota balance.",
        )

    @staticmethod
    def _require_budget(approved: bool, estimate: float | None, ceiling: float | None):
        if approved is not True:
            raise PermissionError("Explicit Lambda Cloud paid-compute approval is required.")
        if estimate is None or ceiling is None or ceiling <= 0:
            raise ValueError("A live Lambda price estimate and positive max_cost_usd ceiling are required.")
        if float(estimate) < 0 or float(estimate) > ceiling:
            raise ValueError("Lambda Cloud estimated spend exceeds the approved budget.")

    async def submit(self, workload: WorkloadRequest):
        payload = dict(workload.payload or {})
        instance_type_name = payload.pop("instance_type_name", None)
        region_name = payload.pop("region_name", None)
        ssh_key_names = payload.pop("ssh_key_names", [])
        file_system_names = payload.pop("file_system_names", [])
        file_system_mounts = payload.pop("file_system_mounts", [])
        approved = payload.pop("paid_compute_approved", False)
        estimate = payload.pop("estimated_total_usd", None)
        if not instance_type_name or not region_name:
            raise ValueError("Lambda instance_type_name and region_name are required.")
        if not isinstance(ssh_key_names, list) or len(ssh_key_names) != 1:
            raise ValueError("Lambda Cloud currently requires exactly one SSH key name.")
        if not isinstance(file_system_names, list) or not all(isinstance(x, str) for x in file_system_names):
            raise ValueError("Lambda filesystem names must be a list of strings.")
        if not isinstance(file_system_mounts, list) or not all(isinstance(x, dict) for x in file_system_mounts):
            raise ValueError("Lambda filesystem mounts must be a list of objects.")
        if not all(isinstance(x, str) and x for x in ssh_key_names):
            raise ValueError("Lambda SSH key name must be a non-empty string.")
        if workload.max_runtime_minutes is None or workload.max_runtime_minutes <= 0:
            raise ValueError("A finite max_runtime_minutes is required.")
        allowed = {"hostname", "name", "image", "user_data", "tags", "firewall_rulesets", "workspace_id"}
        unknown = set(payload) - allowed
        if unknown:
            raise ValueError(f"Unsupported Lambda launch options: {sorted(unknown)}")
        if "user_data" in payload and len(str(payload["user_data"]).encode("utf-8")) > 1024 * 1024:
            raise ValueError("Lambda cloud-init user_data must not exceed 1MB.")
        if payload.get("hostname") and not re.fullmatch(r"[a-z0-9][0-9a-z-]{0,62}", payload["hostname"]):
            raise ValueError("Lambda hostname must match the documented hostname format.")
        if payload.get("name") and len(payload["name"]) > 64:
            raise ValueError("Lambda instance name must be 64 characters or fewer.")
        tags = payload.get("tags", [])
        if not isinstance(tags, list) or not all(
            isinstance(tag, dict) and isinstance(tag.get("key"), str) and isinstance(tag.get("value"), str)
            and re.fullmatch(r"[a-z][a-z0-9-:]{0,54}", tag["key"])
            and len(tag["value"]) <= 128 for tag in tags
        ):
            raise ValueError("Lambda tags must match the documented key/value format.")
        if any(tag["key"].startswith("lambda-ai-") for tag in tags):
            raise ValueError("Lambda tag keys beginning lambda-ai- are reserved.")
        if payload.get("firewall_rulesets") is not None and (
            not isinstance(payload["firewall_rulesets"], list) or
            not all(isinstance(item, dict) and isinstance(item.get("id"), str) for item in payload["firewall_rulesets"])
        ):
            raise ValueError("firewall_rulesets must be a list of {id} objects.")
        if payload.get("image") is not None and not (
            isinstance(payload["image"], dict) and
            ((isinstance(payload["image"].get("id"), str) and not payload["image"].get("family")) or
             (isinstance(payload["image"].get("family"), str) and not payload["image"].get("id")))
        ):
            raise ValueError("Lambda image must specify exactly one of image id or family.")
        if "user_data" in payload and not isinstance(payload["user_data"], str):
            raise ValueError("Lambda cloud-init user_data must be plain text.");
        ssh_keys = await self.list_ssh_keys(workspace_id=payload.get("workspace_id"))
        available_ssh_names = {item.get("name") for item in ssh_keys.get("data", [])}
        if ssh_key_names[0] not in available_ssh_names:
            raise ValueError("The selected Lambda SSH key does not exist in this workspace.")
        if file_system_names or file_system_mounts:
            filesystems = await self.list_filesystems(workspace_id=payload.get("workspace_id"))
            by_name = {item.get("name"): item for item in filesystems.get("data", [])}
            by_id = {item.get("id"): item for item in filesystems.get("data", [])}
            for fs_name in file_system_names:
                fs = by_name.get(fs_name)
                if not fs or fs.get("region", {}).get("name") != region_name:
                    raise ValueError(f"Lambda filesystem {fs_name} is missing or in a different region.")
            for mount in file_system_mounts:
                fs = by_id.get(mount.get("file_system_id"))
                if not fs or fs.get("region", {}).get("name") != region_name:
                    raise ValueError("Lambda filesystem mount must reference an existing filesystem in the same region.")
        if payload.get("image") is not None:
            images = await self.list_images(workspace_id=payload.get("workspace_id"))
            image = payload["image"]
            found = any(
                (image.get("id") and item.get("id") == image.get("id") or
                 image.get("family") and item.get("family") == image.get("family")) and
                item.get("region", {}).get("name") == region_name
                for item in images.get("data", [])
            )
            if not found:
                raise ValueError("The selected Lambda image is unavailable in the requested region.")
        if payload.get("firewall_rulesets"):
            rulesets = await self.list_firewall_rulesets(workspace_id=payload.get("workspace_id"))
            available = {item.get("id"): item for item in rulesets.get("data", [])}
            for requested in payload["firewall_rulesets"]:
                ruleset = available.get(requested["id"])
                if not ruleset or ruleset.get("region", {}).get("name") != region_name:
                    raise ValueError("One or more Lambda firewall rulesets are missing or in a different region.")
        for mount in file_system_mounts:
            if not isinstance(mount.get("file_system_id"), str) or not re.fullmatch(
                r"^(/home|/lambda/nfs|/data)(/[a-zA-Z0-9-]+)*$", mount.get("mount_point", "")
            ):
                raise ValueError("Lambda filesystem mounts require an existing file_system_id and an allowed mount path.")
        types = await self.list_instance_types(workspace_id=payload.get("workspace_id"))
        record = types.get("data", {}).get(instance_type_name)
        if not record:
            raise ValueError(f"Lambda instance type is not available: {instance_type_name}")
        regions = {region.get("name") for region in record.get("regions_with_capacity_available", [])}
        if region_name not in regions:
            raise RuntimeError(f"Lambda instance type {instance_type_name} currently has no advertised capacity in {region_name}.")
        instance_type = record.get("instance_type", {})
        price = float(instance_type.get("price_cents_per_hour", 0)) / 100
        if price <= 0:
            raise ValueError("Lambda did not return a valid live price for this instance type.")
        compute_estimate = price * workload.max_runtime_minutes / 60
        if (file_system_names or file_system_mounts) and estimate is None:
            raise ValueError("Provide estimated_total_usd including persistent filesystem charges.")
        total_estimate = float(estimate) if estimate is not None else compute_estimate
        if total_estimate < compute_estimate:
            raise ValueError("Estimated total is below the live compute-only estimate.")
        self._require_budget(approved, total_estimate, workload.max_cost_usd)
        body = {
            "region_name": region_name, "instance_type_name": instance_type_name,
            "ssh_key_names": ssh_key_names, "file_system_names": file_system_names,
            "file_system_mounts": file_system_mounts, **payload,
        }
        result = await self._request("POST", "/instance-operations/launch", json=body)
        ids = result.get("data", {}).get("instance_ids", [])
        if len(ids) != 1:
            raise RuntimeError(f"Lambda launch expected one instance but returned {len(ids)}.")
        instance_id = str(ids[0])
        self._owned_instances.add(instance_id)
        return ExecutionRef(
            provider=self.name, execution_id=instance_id,
            submitted_at=datetime.now(timezone.utc),
            metadata={"instance_type": instance_type_name, "region": region_name,
                      "price_per_hour_usd": price, "estimated_compute_cost_usd": compute_estimate,
                      "estimated_total_usd": total_estimate,
                      "deadline_seconds": workload.max_runtime_minutes * 60,
                      "deadline_at": (datetime.now(timezone.utc) + timedelta(minutes=workload.max_runtime_minutes)).isoformat()},
        )

    async def restart_instance(self, instance_id: str, paid_compute_approved: bool = False,
                               estimated_total_usd: float | None = None,
                               max_cost_usd: float | None = None):
        self._require_budget(paid_compute_approved, estimated_total_usd, max_cost_usd)
        current = await self._request("GET", f"/instances/{quote(instance_id, safe='')}")
        instance = current.get("data", current)
        if not instance.get("actions", {}).get("restart", {}).get("available", False):
            raise RuntimeError("Lambda reports restart is currently unavailable for this instance.")
        return await self._request("POST", "/instance-operations/restart",
                                   json={"instance_ids": [instance_id]})

    async def terminate_instance(self, instance_id: str, confirmed: bool = False,
                                 user_requested: bool = False):
        if not confirmed:
            raise PermissionError("Terminating a Lambda instance destroys its local disk; explicit confirmation required.")
        current = await self._request("GET", f"/instances/{quote(instance_id, safe='')}")
        instance = current.get("data", current)
        if not instance.get("actions", {}).get("terminate", {}).get("available", False):
            raise RuntimeError("Lambda reports termination is currently unavailable for this instance.")
        if instance_id not in self._owned_instances and not user_requested:
            raise PermissionError("OMNIGRID may terminate only instances it created unless the user explicitly requests termination.")
        result = await self._request("POST", "/instance-operations/terminate",
                                     json={"instance_ids": [instance_id]})
        self._owned_instances.discard(instance_id)
        return result

    async def get_status(self, execution_id: str):
        result = await self.get_instance(execution_id)
        instance = result.get("data", result)
        return ExecutionStatus(
            execution_id=execution_id, state=str(instance.get("status", "unknown")).lower(),
            message=f"region={instance.get('region', {}).get('name')}; ip={instance.get('ip')}",
        )

    async def get_logs(self, execution_id: str):
        result = await self.get_instance(execution_id)
        instance = result.get("data", result)
        return {
            "message": "Lambda Cloud instance API does not expose generic console logs. Connect over SSH or use Jupyter.",
            "ip": instance.get("ip"), "hostname": instance.get("hostname"),
            "jupyter_url": instance.get("jupyter_url"),
        }

    async def cancel(self, execution_id: str):
        await self.terminate_instance(execution_id, confirmed=True, user_requested=True)
        return True

    async def collect_outputs(self, execution_id: str):
        return []
