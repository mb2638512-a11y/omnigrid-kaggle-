"""Docker Engine provider for local PC, VPS and remote SSH Docker hosts.

Containers run with a restrictive default security profile. The adapter never
enables privileged mode, host networking, host mounts or published ports.
"""
from __future__ import annotations

import asyncio
import re
from datetime import datetime, timezone
from typing import Any

from .base import (
    CapacityOffer, ExecutionRef, ExecutionStatus, QuotaConfidence,
    QuotaSnapshot, ResourceKind, WorkloadRequest,
)


class DockerEngineProvider:
    name = "docker"
    DEFAULT_IMAGES = {"python:3.12-slim", "python:3.11-slim", "nginx:stable"}

    def __init__(self, docker_host: str | None = None,
                 allowed_images: set[str] | None = None,
                 client: Any = None, use_ssh_client: bool = True,
                 provider_id: str = "docker"):

        self.name = provider_id
        self.docker_host = docker_host
        self.allowed_images = allowed_images or set(self.DEFAULT_IMAGES)
        self._client = client
        self.use_ssh_client = use_ssh_client

    def _get_client(self):
        if self._client is None:
            try:
                import docker
            except ImportError as exc:
                raise RuntimeError("Install docker to enable Docker Engine workers.") from exc
            if self.docker_host:
                self._client = docker.DockerClient(
                    base_url=self.docker_host, use_ssh_client=self.use_ssh_client
                )
            else:
                self._client = docker.from_env()
        return self._client

    async def close(self):
        if self._client is not None:
            await asyncio.to_thread(self._client.close)
            self._client = None

    async def capabilities(self):
        return {
            "containers": ["create", "start", "list", "inspect", "stop", "restart", "remove", "logs", "stats", "exec"],
            "images": ["list", "pull"],
            "volumes": ["create", "list", "inspect", "remove"],
            "networks": ["list"],
            "remote_transport": ["local_socket", "ssh"],
            "security_defaults": ["read_only_rootfs", "no_new_privileges", "drop_all_capabilities", "pids_limit", "no_host_mounts", "no_published_ports", "no_privileged"],
            "gpu": "Docker device requests when host runtime exposes compatible GPU devices",
        }

    async def get_host_usage(self):
        client = self._get_client()
        info = await asyncio.to_thread(client.info)
        running = await asyncio.to_thread(
            client.containers.list, all=True, filters={"status": "running"}
        )
        reserved_cpu = 0.0
        reserved_memory = 0
        reserved_gpu = 0
        for container in running:
            await asyncio.to_thread(container.reload)
            host = container.attrs.get("HostConfig", {})
            nano_cpus = host.get("NanoCpus") or 0
            if nano_cpus:
                reserved_cpu += float(nano_cpus) / 1_000_000_000
            elif host.get("CpuQuota") and host.get("CpuPeriod"):
                reserved_cpu += float(host["CpuQuota"]) / float(host["CpuPeriod"])
            reserved_memory += int(host.get("Memory") or 0)
            for request in host.get("DeviceRequests") or []:
                if "gpu" in str(request.get("Capabilities", [])).lower():
                    count = request.get("Count", 0)
                    reserved_gpu += max(0, int(count)) if int(count) > 0 else 0
        total_cpu = float(info.get("NCPU") or 0)
        total_memory = int(info.get("MemTotal") or 0)
        return {
            "total_cpu_cores": total_cpu, "reserved_cpu_cores": reserved_cpu,
            "available_cpu_cores_estimate": max(0.0, total_cpu - reserved_cpu),
            "total_memory_bytes": total_memory, "reserved_memory_bytes": reserved_memory,
            "available_memory_bytes_estimate": max(0, total_memory - reserved_memory),
            "reserved_gpu_count": reserved_gpu,
            "running_containers": len(running),
        }

    async def discover_capacity(self):
        info = await asyncio.to_thread(self._get_client().info)
        usage = await self.get_host_usage()
        cpu = usage["available_cpu_cores_estimate"]
        mem = usage["available_memory_bytes_estimate"]
        return [CapacityOffer(
            provider=self.name, resource=ResourceKind.CPU,
            accelerator=None, cpu_cores=cpu,
            memory_gib=(float(mem) / (1024 ** 3)),
            accelerator_memory_gib=None, region=None,
            available=cpu > 0 and mem > 0,
            observed_at=datetime.now(timezone.utc),
            limitations=(f"docker_host:{self.docker_host or 'local'}",
                         "capacity_is_reserved_resource_estimate_not_live_cpu_load"),
            cost_per_hour_usd=None,
        )]

    async def read_quota(self, resource: ResourceKind):
        info = await asyncio.to_thread(self._get_client().info)
        return QuotaSnapshot(
            provider=self.name, account_ref=self.docker_host or "local-docker-host",
            resource=resource, limit_hours=None, consumed_hours=None,
            available_hours=None, window_resets_at=None,
            observed_at=datetime.now(timezone.utc), confidence=QuotaConfidence.UNKNOWN,
            source=f"Docker host reports {info.get('NCPU')} CPU cores and {info.get('MemTotal')} bytes RAM; these are host totals, not remaining GPU-hour quota.",
        )

    async def list_containers(self, all: bool = True, filters: dict[str, Any] | None = None):
        return await asyncio.to_thread(
            self._get_client().containers.list, all=all, filters=filters or {}
        )

    async def list_images(self):
        return await asyncio.to_thread(self._get_client().images.list)

    async def list_volumes(self):
        return await asyncio.to_thread(self._get_client().volumes.list)

    async def create_volume(self, name: str, labels: dict[str, str] | None = None):
        return await asyncio.to_thread(
            self._get_client().volumes.create, name=name, labels=labels or {}
        )

    async def delete_volume(self, name: str, confirmed: bool = False):
        if not confirmed:
            raise PermissionError("Removing a Docker volume permanently deletes its data.")
        volume = await asyncio.to_thread(self._get_client().volumes.get, name)
        return await asyncio.to_thread(volume.remove)

    async def submit(self, workload: WorkloadRequest):
        payload = dict(workload.payload or {})
        image = payload.pop("image", "python:3.12-slim")
        command = payload.pop("command", None)
        if image not in self.allowed_images:
            raise PermissionError(f"Docker image is not allowlisted: {image}")
        if not isinstance(command, list) or not command or not all(isinstance(x, str) for x in command):
            raise ValueError("payload.command must be a non-empty argv list.")
        if workload.max_runtime_minutes is None or workload.max_runtime_minutes <= 0:
            raise ValueError("A finite max_runtime_minutes is required.")
        allowed = {
            "environment", "cpu_cores", "memory_mib", "pids_limit", "gpu_count",
            "network", "workdir", "user", "labels", "runtime", "read_only", "volume_mounts",
        }
        unknown = set(payload) - allowed
        if unknown:
            raise ValueError(f"Unsupported Docker Engine options: {sorted(unknown)}")
        cpu_cores = float(payload.pop("cpu_cores", 1))
        memory_mib = int(payload.pop("memory_mib", 1024))
        pids_limit = int(payload.pop("pids_limit", 128))
        if cpu_cores <= 0 or not 64 <= memory_mib <= 65536 or not 16 <= pids_limit <= 4096:
            raise ValueError("Docker resource limits are outside OMNIGRID policy.")
        gpu_count = int(payload.pop("gpu_count", 0))
        if gpu_count < 0 or gpu_count > 8:
            raise ValueError("gpu_count must be between 0 and 8.")
        network = payload.pop("network", "none")
        if network not in {"none", "bridge"}:
            raise ValueError("Only isolated none or standard bridge networking is allowed.")
        user = payload.pop("user", "10001:10001")
        if str(user).lower() in {"0", "root", "0:0", "root:root"}:
            raise PermissionError("Docker workers must not run as root.")
        runtime = payload.pop("runtime", None)
        if runtime not in {None, "runsc"}:
            raise PermissionError("Only the default runtime or configured gVisor runsc runtime is allowed.")
        labels = dict(payload.pop("labels", {}))
        if not all(isinstance(k, str) and isinstance(v, str) for k, v in labels.items()):
            raise ValueError("Docker labels must be string key/value pairs.")
        timeout_seconds = workload.max_runtime_minutes * 60
        labels.update({
            "omnigrid.managed": "true",
            "omnigrid.job_id": workload.job_id,
            "omnigrid.timeout_seconds": str(timeout_seconds),
        })
        environment = payload.pop("environment", {})
        if not all(isinstance(k, str) and isinstance(v, str) for k, v in environment.items()):
            raise ValueError("Docker environment must be string key/value pairs.")
        read_only = payload.pop("read_only", True)
        if read_only is not True:
            raise PermissionError("OMNIGRID containers must use a read-only root filesystem.")
        volume_mounts = payload.pop("volume_mounts", {})
        if not isinstance(volume_mounts, dict):
            raise ValueError("volume_mounts must map container paths to existing Docker named volumes.")
        volumes = {}
        for mount_path, volume_name in volume_mounts.items():
            if not isinstance(mount_path, str) or not mount_path.startswith("/") or mount_path == "/":
                raise ValueError("Docker named-volume mount paths must be absolute non-root paths.")
            await asyncio.to_thread(self._get_client().volumes.get, volume_name)
            volumes[volume_name] = {"bind": mount_path, "mode": "rw"}
        if not isinstance(environment, dict):
            raise ValueError("environment must be a key/value object.")
        device_requests = None
        if gpu_count:
            try:
                from docker.types import DeviceRequest
            except ImportError as exc:
                raise RuntimeError("Docker SDK DeviceRequest support is required for GPU workloads.") from exc
            device_requests = [DeviceRequest(count=gpu_count, capabilities=[["gpu"]])]
        client = self._get_client()
        image_exists = await asyncio.to_thread(
            lambda: any(image == tag for item in client.images.list() for tag in item.tags)
        )
        if not image_exists:
            await asyncio.to_thread(client.images.pull, image)
        container = await asyncio.to_thread(
            client.containers.create,
            image=image, command=command, detach=True,
            name=("og-" + re.sub(r"[^A-Za-z0-9_.-]", "-", workload.job_id))[:120],
            environment=environment, labels=labels,
            nano_cpus=int(cpu_cores * 1_000_000_000),
            mem_limit=f"{memory_mib}m", pids_limit=pids_limit,
            network=network, working_dir=payload.pop("workdir", None),
            user=user, runtime=runtime,
            read_only=True, cap_drop=["ALL"],
            security_opt=["no-new-privileges:true"],
            tmpfs={"/tmp": "rw,noexec,nosuid,size=64m"},
            memswap_limit=f"{memory_mib}m",
            init=True, privileged=False, volumes=volumes, ports=None,
            device_requests=device_requests,
        )
        await asyncio.to_thread(container.start)
        return ExecutionRef(
            provider=self.name, execution_id=str(container.id),
            submitted_at=datetime.now(timezone.utc),
            metadata={"image": image, "host": self.docker_host or "local",
                      "cpu_cores": cpu_cores, "memory_mib": memory_mib, "gpu_count": gpu_count,
                      "volume_mounts": volume_mounts,
                      "timeout_seconds": timeout_seconds},
        )

    async def _container(self, container_id: str):
        return await asyncio.to_thread(self._get_client().containers.get, container_id)

    async def get_status(self, execution_id: str):
        container = await self._container(execution_id)
        await asyncio.to_thread(container.reload)
        state = container.attrs.get("State", {})
        status = container.status or state.get("Status", "unknown")
        return ExecutionStatus(
            execution_id=execution_id, state=str(status).lower(),
            message=f"exit_code={state.get('ExitCode')}" if state.get("ExitCode") is not None else None,
        )

    async def get_logs(self, execution_id: str):
        container = await self._container(execution_id)
        output = await asyncio.to_thread(container.logs, stdout=True, stderr=True, tail=1000)
        return output.decode("utf-8", errors="replace") if isinstance(output, bytes) else str(output)

    async def get_stats(self, execution_id: str):
        container = await self._container(execution_id)
        return await asyncio.to_thread(container.stats, stream=False)

    async def exec_command(self, execution_id: str, command: list[str]):
        if not command or not all(isinstance(x, str) for x in command):
            raise ValueError("command must be a non-empty argv list.")
        container = await self._container(execution_id)
        result = await asyncio.to_thread(container.exec_run, command, demux=True)
        stdout, stderr = result.output if isinstance(result.output, tuple) else (result.output, b"")
        return {
            "exit_code": result.exit_code,
            "stdout": (stdout or b"").decode("utf-8", errors="replace"),
            "stderr": (stderr or b"").decode("utf-8", errors="replace"),
        }

    async def cancel(self, execution_id: str):
        container = await self._container(execution_id)
        await asyncio.to_thread(container.stop, timeout=10)
        return True

    async def restart(self, execution_id: str):
        container = await self._container(execution_id)
        await asyncio.to_thread(container.restart, timeout=10)
        return True

    async def delete_container(self, execution_id: str, confirmed: bool = False):
        if not confirmed:
            raise PermissionError("Removing a Docker container requires explicit confirmation.")
        container = await self._container(execution_id)
        await asyncio.to_thread(container.remove, force=False, v=True)
        return True

    async def collect_outputs(self, execution_id: str):
        return []
