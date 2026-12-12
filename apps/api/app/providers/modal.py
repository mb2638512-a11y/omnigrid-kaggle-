"""Modal Sandbox adapter using official Modal Python SDK.

A Sandbox is a managed isolated container, not a VM that OMNIGRID owns. This
adapter requires user-authorized Modal credentials and an explicit cost quote
and spend ceiling for any compute provisioning.
"""
from __future__ import annotations

import asyncio
import inspect
import re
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
            "storage": ["named_volume_list_create_delete", "named_volume_mounts", "filesystem_snapshots", "mount_unmount_images", "volume_reload"],
            "filesystem": ["list", "read_text", "write_text", "remove"],
            "resource_limits": ["cpu_request_and_hard_limit", "memory_request_and_hard_limit"],
            "network": ["block_network", "encrypted_ports", "http2_ports", "unencrypted_ports", "outbound_allowlists", "connect_tokens"],
            "observability": ["sandbox_entrypoint_logs", "stdout", "stderr", "return_code", "workspace_billing_rates", "billing_reports"],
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
            "image", "registry_secret_name", "gpu", "cpu", "cpu_limit",
            "memory_mib", "memory_limit_mib", "timeout", "idle_timeout",
            "region", "cloud", "workdir", "env", "volume_mounts",
            "secret_names", "encrypted_ports", "h2_ports", "unencrypted_ports",
            "runtime", "block_network", "outbound_cidr_allowlist",
            "outbound_domain_allowlist", "inbound_cidr_allowlist",
            "include_oidc_identity_token", "pty", "name",
        }
        unknown = set(payload) - allowed
        if unknown:
            raise ValueError(f"Unsupported Modal Sandbox options: {sorted(unknown)}")
        sdk, client = self._modal(), self._get_client()
        app = await asyncio.to_thread(
            sdk.App.lookup, self.app_name, client=client, create_if_missing=True
        )
        image_name = payload.pop("image", "python:3.12-slim")
        registry_secret_name = payload.pop("registry_secret_name", None)
        registry_secret = sdk.Secret.from_name(registry_secret_name, client=client) if registry_secret_name else None
        image = sdk.Image.from_registry(image_name, secret=registry_secret)
        volume_mounts = payload.pop("volume_mounts", {})
        if not isinstance(volume_mounts, dict):
            raise ValueError("volume_mounts must map absolute mount paths to existing Modal Volume names.")
        if any(not isinstance(path, str) or not path.startswith("/") or path == "/" for path in volume_mounts):
            raise ValueError("Volume mount paths must be absolute non-root paths.")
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
        if timeout <= 0:
            raise ValueError("Modal Sandbox timeout must be positive.")
        idle_timeout = payload.get("idle_timeout")
        if idle_timeout is not None:
            idle_timeout = int(idle_timeout)
            if idle_timeout <= 0:
                raise ValueError("Modal idle_timeout must be positive.")
            payload["idle_timeout"] = min(idle_timeout, timeout)
        runtime = payload.get("runtime")
        if runtime not in {None, "gvisor", "vm"}:
            raise ValueError("Modal Sandbox runtime must be gvisor or vm.")
        block_network = payload.get("block_network", False)
        if block_network and any(payload.get(key) for key in ("encrypted_ports", "h2_ports", "unencrypted_ports")):
            raise ValueError("Modal block_network cannot be combined with exposed ports.")
        env = payload.get("env", {})
        if not isinstance(env, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in env.items()):
            raise ValueError("Modal env must be a string key/value object.")
        cpu_request = float(payload.pop("cpu", 1))
        cpu_limit = float(payload.pop("cpu_limit", cpu_request))
        memory_request = int(payload.pop("memory_mib", 1024))
        memory_limit = int(payload.pop("memory_limit_mib", memory_request))
        if cpu_request <= 0 or cpu_limit < cpu_request:
            raise ValueError("Modal cpu_limit must be greater than or equal to a positive CPU request.")
        if memory_request <= 0 or memory_limit < memory_request:
            raise ValueError("Modal memory_limit_mib must be greater than or equal to a positive memory request.")
        sandbox_name = payload.pop("name", None) or ("og-" + re.sub(r"[^A-Za-z0-9._-]", "-", workload.job_id)[:56])
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}", sandbox_name):
            raise ValueError("Modal Sandbox name must be 1-64 valid alphanumeric/dash/dot/underscore characters.")
        sandbox = await asyncio.to_thread(
            sdk.Sandbox.create,
            *command,
            app=app, image=image, name=sandbox_name,
            tags={"omnigrid_job_id": workload.job_id, "omnigrid_provider": self.name},
            secrets=secrets, volumes=volumes, timeout=timeout,
            cpu=(cpu_request, cpu_limit), memory=(memory_request, memory_limit),
            client=client, **payload,
        )
        return ExecutionRef(
            provider=self.name, execution_id=str(sandbox.object_id),
            submitted_at=datetime.now(timezone.utc),
            metadata={"app_name": self.app_name, "sandbox_name": sandbox_name,
                      "image": image_name, "timeout_seconds": timeout,
                      "cpu_request": cpu_request, "cpu_limit": cpu_limit,
                      "memory_request_mib": memory_request, "memory_limit_mib": memory_limit},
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

    async def wait(self, execution_id: str):
        sandbox = self._sandbox(execution_id)
        return await asyncio.to_thread(sandbox.wait, raise_on_termination=False)

    async def detach(self, execution_id: str):
        sandbox = self._sandbox(execution_id)
        return await asyncio.to_thread(sandbox.detach)

    async def read_stdout_stderr(self, execution_id: str):
        sandbox = self._sandbox(execution_id)
        stdout, stderr = await asyncio.gather(
            asyncio.to_thread(sandbox.stdout.read),
            asyncio.to_thread(sandbox.stderr.read),
        )
        return {"stdout": stdout, "stderr": stderr}

    async def snapshot_filesystem(self, execution_id: str, ttl_seconds: int = 30 * 86400):
        sandbox = self._sandbox(execution_id)
        image = await asyncio.to_thread(sandbox.snapshot_filesystem, ttl=ttl_seconds)
        return {"image_id": image.object_id, "ttl_seconds": ttl_seconds}

    async def snapshot_directory(self, execution_id: str, path: str, ttl_seconds: int = 30 * 86400):
        sandbox = self._sandbox(execution_id)
        image = await asyncio.to_thread(sandbox.snapshot_directory, path, ttl=ttl_seconds)
        return {"image_id": image.object_id, "ttl_seconds": ttl_seconds}

    async def mount_image(self, execution_id: str, path: str, image_id: str):
        sandbox = self._sandbox(execution_id)
        image = self._modal().Image.from_id(image_id, client=self._get_client())
        await asyncio.to_thread(sandbox.mount_image, path, image)
        return True

    async def unmount_image(self, execution_id: str, path: str):
        sandbox = self._sandbox(execution_id)
        await asyncio.to_thread(sandbox.unmount_image, path)
        return True

    async def reload_volumes(self, execution_id: str):
        sandbox = self._sandbox(execution_id)
        await asyncio.to_thread(sandbox.reload_volumes)
        return True

    async def list_files(self, execution_id: str, path: str):
        sandbox = self._sandbox(execution_id)
        return await asyncio.to_thread(sandbox.filesystem.list_files, path)

    async def read_text(self, execution_id: str, path: str):
        sandbox = self._sandbox(execution_id)
        return await asyncio.to_thread(sandbox.filesystem.read_text, path)

    async def write_text(self, execution_id: str, path: str, content: str):
        sandbox = self._sandbox(execution_id)
        await asyncio.to_thread(sandbox.filesystem.write_text, content, path)
        return True

    async def remove_path(self, execution_id: str, path: str, recursive: bool = False,
                          confirmed: bool = False):
        if not confirmed:
            raise PermissionError("Removing sandbox files requires explicit confirmation.")
        sandbox = self._sandbox(execution_id)
        await asyncio.to_thread(sandbox.filesystem.remove, path, recursive=recursive)
        return True

    async def list_volumes(self):
        sdk, client = self._modal(), self._get_client()
        return await asyncio.to_thread(sdk.Volume.objects.list, client=client)

    async def create_volume(self, name: str, *, estimated_storage_cost_usd: float | None = None,
                            max_cost_usd: float | None = None,
                            paid_compute_approved: bool = False):
        self._require_spend_approval(paid_compute_approved, estimated_storage_cost_usd, max_cost_usd)
        sdk, client = self._modal(), self._get_client()
        await asyncio.to_thread(sdk.Volume.objects.create, name, allow_existing=True, client=client)
        return {"name": name, "created_or_existing": True}

    async def delete_volume(self, name: str, confirmed: bool = False):
        if not confirmed:
            raise PermissionError("Deleting a Modal Volume permanently removes stored data.")
        sdk, client = self._modal(), self._get_client()
        result = sdk.Volume.objects.delete(name, client=client)
        return await result if inspect.isawaitable(result) else result

    async def get_tunnels(self, execution_id: str):
        sandbox = self._sandbox(execution_id)
        return await asyncio.to_thread(sandbox.tunnels)

    async def create_connect_token(self, execution_id: str, port: int = 8080,
                                   user_metadata: dict[str, Any] | None = None):
        sandbox = self._sandbox(execution_id)
        return await asyncio.to_thread(
            sandbox.create_connect_token, user_metadata=user_metadata, port=port
        )

    async def collect_outputs(self, execution_id: str):
        return []
