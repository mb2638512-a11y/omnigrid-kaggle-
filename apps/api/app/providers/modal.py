"""Modal Sandbox adapter using official Modal Python SDK.

A Sandbox is a managed isolated container, not a VM that OMNIGRID owns. This
adapter requires user-authorized Modal credentials and an explicit cost quote
and spend ceiling for any compute provisioning.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import Any

from .base import (
    CapacityOffer, ExecutionRef, ExecutionStatus, QuotaConfidence,
    QuotaSnapshot, ResourceKind, WorkloadRequest,
)


class ModalSandboxProvider:
    name = "modal"

    def __init__(self, token_id: str, token_secret: str,
                 app_name: str = "omnigrid-compute", sdk: Any = None):
        if not token_id or not token_secret:
            raise ValueError("User-authorized Modal token ID and secret are required.")
        self.token_id = token_id
        self.token_secret = token_secret
        self.app_name = app_name
        self._sdk = sdk
        self._client = None

    def _modal(self):
        if self._sdk is None:
            try:
                import modal as sdk
            except ImportError as exc:
                raise RuntimeError("Install modal to enable Modal Sandbox compute.") from exc
            self._sdk = sdk
        return self._sdk

    def _get_client(self):
        if self._client is None:
            self._client = self._modal().Client.from_credentials(
                self.token_id, self.token_secret
            )
        return self._client

    async def close(self):
        if self._client is not None:
            await asyncio.to_thread(self._client.close)
            self._client = None

    @staticmethod
    def _require_spend_approval(approved: bool, estimate: float | None, ceiling: float | None):
        if approved is not True:
            raise PermissionError("Explicit paid-compute approval is required for Modal Sandboxes.")
        if estimate is None or ceiling is None or ceiling <= 0:
            raise ValueError("A live Modal cost estimate and positive max_cost_usd ceiling are required.")
        if float(estimate) < 0 or float(estimate) > ceiling:
            raise ValueError("Estimated Modal spend exceeds the approved budget.")

    async def capabilities(self):
        return {
            "sandbox": ["create", "list", "get", "poll", "wait", "terminate", "exec", "detach"],
            "resources": ["gpu", "cpu", "memory", "cloud", "region"],
            "runtime": ["gvisor", "vm"],
            "storage": ["named_volumes", "cloud_bucket_mounts", "filesystem_snapshots"],
            "network": ["block_network", "encrypted_ports", "http2_ports", "unencrypted_ports", "outbound_policy", "connect_tokens"],
            "observability": ["sandbox_logs", "stdout", "stderr", "return_code", "app_stats", "workspace_billing_rates", "billing_reports"],
            "quota": "live capacity is scheduler-controlled; no universal remaining GPU-hour quota",
        }

    async def discover_capacity(self):
        # Modal schedules Sandboxes against live capacity; it does not expose a stable
        # public GPU inventory/remaining-capacity endpoint through this adapter.
        return []

    async def read_quota(self, resource: ResourceKind):
        return QuotaSnapshot(
            provider=self.name, account_ref="connected-modal-workspace",
            resource=resource, limit_hours=None, consumed_hours=None,
            available_hours=None, window_resets_at=None,
            observed_at=datetime.now(timezone.utc), confidence=QuotaConfidence.UNKNOWN,
            source="Modal does not expose a universal remaining GPU-hour quota snapshot.",
        )

    def _sandbox(self, sandbox_id: str):
        return self._modal().Sandbox.from_id(sandbox_id, client=self._get_client())

    async def list_sandboxes(self, tags: dict[str, str] | None = None):
        sdk, client = self._modal(), self._get_client()
        async def collect():
            items = []
            async for sandbox in sdk.Sandbox.list(tags=tags, client=client):
                items.append({
                    "id": sandbox.object_id,
                    "returncode": sandbox.returncode(),
                    "tags": sandbox.get_tags(),
                })
            return items
        return await collect()

    async def get_billing_rates(self):
        workspace = self._modal().Workspace.from_context(client=self._get_client())
        return await asyncio.to_thread(workspace.billing.rates)

    async def get_billing_report(self, start, end=None, resolution: str = "d"):
        workspace = self._modal().Workspace.from_context(client=self._get_client())
        return await asyncio.to_thread(
            workspace.billing.report, start=start, end=end, resolution=resolution
        )

    async def submit(self, workload: WorkloadRequest):
        payload = dict(workload.payload or {})
        self._require_spend_approval(
            payload.pop("paid_compute_approved", False),
            payload.pop("estimated_total_usd", None),
            workload.max_cost_usd,
        )
        command = payload.pop("command", None)
        if not isinstance(command, list) or not command or not all(isinstance(x, str) for x in command):
            raise ValueError("payload.command must be a non-empty argv list.")
        if workload.max_runtime_minutes is None or workload.max_runtime_minutes <= 0:
            raise ValueError("A finite max_runtime_minutes is required.")
        allowed = {
            "image", "gpu", "cpu", "memory_mib", "timeout", "idle_timeout",
            "region", "cloud", "workdir", "env", "volume_mounts",
            "secret_names", "encrypted_ports", "h2_ports", "unencrypted_ports",
            "runtime", "block_network", "name",
        }
        unknown = set(payload) - allowed
        if unknown:
            raise ValueError(f"Unsupported Modal Sandbox options: {sorted(unknown)}")
        sdk, client = self._modal(), self._get_client()
        app = await asyncio.to_thread(
            sdk.App.lookup, self.app_name, client=client, create_if_missing=True
        )
        image_name = payload.pop("image", "python:3.12-slim")
        image = sdk.Image.from_registry(image_name)
        volume_mounts = payload.pop("volume_mounts", {})
        if not isinstance(volume_mounts, dict):
            raise ValueError("volume_mounts must map absolute mount paths to existing Modal Volume names.")
        volumes = {
            mount_path: sdk.Volume.from_name(volume_name, client=client)
            for mount_path, volume_name in volume_mounts.items()
        }
        secret_names = payload.pop("secret_names", [])
        if not isinstance(secret_names, list):
            raise ValueError("secret_names must be a list of existing Modal Secret names.")
        secrets = [sdk.Secret.from_name(name, client=client) for name in secret_names]
        timeout = min(
            int(payload.pop("timeout", workload.max_runtime_minutes * 60)),
            workload.max_runtime_minutes * 60,
        )
        memory = payload.pop("memory_mib", None)
        sandbox_name = payload.pop("name", None) or ("og-" + workload.job_id.replace("_", "-")[:56])
        sandbox = await asyncio.to_thread(
            sdk.Sandbox.create,
            *command,
            app=app, image=image, name=sandbox_name,
            tags={"omnigrid_job_id": workload.job_id, "omnigrid_provider": self.name},
            secrets=secrets, volumes=volumes, timeout=timeout,
            memory=memory, client=client, **payload,
        )
        return ExecutionRef(
            provider=self.name, execution_id=str(sandbox.object_id),
            submitted_at=datetime.now(timezone.utc),
            metadata={"app_name": self.app_name, "sandbox_name": sandbox_name,
                      "image": image_name, "timeout_seconds": timeout},
        )

    async def get_status(self, execution_id: str):
        sandbox = self._sandbox(execution_id)
        exit_code = await asyncio.to_thread(sandbox.poll)
        state = "running" if exit_code is None else ("succeeded" if exit_code == 0 else "failed")
        return ExecutionStatus(execution_id=execution_id, state=state,
                               message=None if exit_code is None else f"exit_code={exit_code}")

    async def get_logs(self, execution_id: str):
        sandbox = self._sandbox(execution_id)
        entries = await asyncio.to_thread(lambda: list(sandbox.logs.tail(entries=200)))
        return "".join(str(getattr(entry, "message", "")) for entry in entries)

    async def cancel(self, execution_id: str):
        sandbox = self._sandbox(execution_id)
        await asyncio.to_thread(sandbox.terminate, wait=True)
        return True

    async def exec_command(self, execution_id: str, command: list[str], timeout: int | None = None):
        if not command or not all(isinstance(part, str) for part in command):
            raise ValueError("command must be a non-empty argv list.")
        sandbox = self._sandbox(execution_id)
        process = await asyncio.to_thread(sandbox.exec, *command, timeout=timeout)
        return {
            "stdout": await asyncio.to_thread(process.stdout.read),
            "stderr": await asyncio.to_thread(process.stderr.read),
            "returncode": await asyncio.to_thread(process.wait),
        }

    async def snapshot_directory(self, execution_id: str, path: str, ttl_seconds: int = 30 * 86400):
        sandbox = self._sandbox(execution_id)
        image = await asyncio.to_thread(sandbox.snapshot_directory, path, ttl=ttl_seconds)
        return {"image_id": image.object_id, "ttl_seconds": ttl_seconds}

    async def collect_outputs(self, execution_id: str):
        return []
