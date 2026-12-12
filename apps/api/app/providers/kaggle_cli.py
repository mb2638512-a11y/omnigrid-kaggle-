"""Kaggle CLI provider adapter.

Uses the official Kaggle CLI rather than undocumented private APIs. Quota is
read through `kaggle quota`; notebook stop/cancel is not exposed by the CLI.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Awaitable, Callable

from .base import (
    CapacityOffer, ExecutionRef, ExecutionStatus, QuotaConfidence,
    QuotaSnapshot, ResourceKind, WorkloadRequest,
)


class KaggleCLIProvider:
    name = "kaggle"
    MAX_GPU_CPU_SECONDS = 12 * 60 * 60
    MAX_TPU_SECONDS = 9 * 60 * 60

    def __init__(self, api_token: str, username: str,
                 cli_path: str = "kaggle",
                 runner: Callable[..., Awaitable[Any]] | None = None):
        if not api_token or not username:
            raise ValueError("A user-authorized Kaggle API token and username are required.")
        self.api_token = api_token
        self.username = username
        self.cli_path = cli_path
        self.runner = runner
        self._owned_kernels: set[str] = set()

    def _environment(self):
        env = os.environ.copy()
        env.pop("VERBOSE", None)
        env.pop("VERBOSE_OUTPUT", None)
        env.pop("KAGGLE_API_ENVIRONMENT", None)
        env["KAGGLE_API_TOKEN"] = self.api_token
        env["KAGGLE_USERNAME"] = self.username
        return env

    async def _subprocess_runner(self, args: list[str], cwd: str | None,
                                 env: dict[str, str], timeout: int):
        process = await asyncio.create_subprocess_exec(
            self.cli_path, *args, cwd=cwd, env=env,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        )
        try:
            stdout, stderr = await asyncio.wait_for(process.communicate(), timeout=timeout)
        except asyncio.TimeoutError:
            process.kill()
            await process.wait()
            raise TimeoutError(f"Kaggle CLI command exceeded {timeout} seconds.")
        return type("CLIResult", (), {
            "returncode": process.returncode,
            "stdout": stdout.decode("utf-8", errors="replace"),
            "stderr": stderr.decode("utf-8", errors="replace"),
        })()

    async def _run(self, args: list[str], cwd: str | None = None, timeout: int = 120):
        runner = self.runner or self._subprocess_runner
        result = await runner(args, cwd, self._environment(), timeout)
        stdout = getattr(result, "stdout", "") or ""
        stderr = getattr(result, "stderr", "") or ""
        code = getattr(result, "returncode", 0)
        if code != 0:
            raise RuntimeError(f"Kaggle CLI failed ({code}): {(stderr or stdout)[:1600]}")
        return stdout, stderr

    async def validate_credentials(self):
        stdout, stderr = await self._run(["quota"], timeout=90)
        return {"valid": True, "username": self.username,
                "diagnostic": (stdout or stderr)[:1200]}

    async def capabilities(self):
        return {
            "cli": "official Kaggle CLI",
            "notebooks": ["push_run", "push_no_run", "update", "status", "logs", "pull", "output_download", "files", "delete"],
            "quota": "weekly GPU and TPU usage via kaggle quota",
            "accelerators": ["none", "NvidiaTeslaT4", "TpuV5E8"],
            "timeouts": {"cpu_gpu_seconds": self.MAX_GPU_CPU_SECONDS, "tpu_seconds": self.MAX_TPU_SECONDS},
            "cancel": "not supported by official CLI; stop must be done in Kaggle UI",
            "storage": "notebook working storage is ephemeral; download outputs or checkpoint to external datasets",
            "secrets": "Kaggle notebook secrets must be configured in the Kaggle UI; CLI does not attach them",
        }

    async def get_quota_details(self):
        try:
            stdout, _ = await self._run(["quota", "--format", "json"], timeout=90)
            try:
                return {"format": "json", "data": json.loads(stdout), "raw": stdout}
            except json.JSONDecodeError:
                return {"format": "text", "data": None, "raw": stdout}
        except Exception:
            stdout, _ = await self._run(["quota"], timeout=90)
            return {"format": "text", "data": None, "raw": stdout}

    async def read_quota(self, resource: ResourceKind):
        if resource not in {ResourceKind.GPU, ResourceKind.TPU}:
            return QuotaSnapshot(
                provider=self.name, account_ref=self.username, resource=resource,
                limit_hours=None, consumed_hours=None, available_hours=None,
                window_resets_at=None, observed_at=datetime.now(timezone.utc),
                confidence=QuotaConfidence.UNKNOWN, source="Kaggle quota applies to GPU/TPU accelerators.",
            )
        details = await self.get_quota_details()
        raw = details.get("raw", "")
        data = details.get("data")
        used, limit, remaining, reset_at = self._extract_quota(data, raw, resource)
        confidence = QuotaConfidence.VERIFIED if used is not None or limit is not None else QuotaConfidence.UNKNOWN
        if isinstance(reset_at, str):
            try:
                reset_at = datetime.fromisoformat(reset_at.replace("Z", "+00:00"))
            except ValueError:
                reset_at = None
        return QuotaSnapshot(
            provider=self.name, account_ref=self.username, resource=resource,
            limit_hours=limit, consumed_hours=used, available_hours=remaining,
            window_resets_at=reset_at, observed_at=datetime.now(timezone.utc),
            confidence=confidence,
            source="Official Kaggle CLI quota output; unrecognized output is retained as unknown, never inferred.",
        )

    @staticmethod
    def _extract_quota(data: Any, raw: str, resource: ResourceKind):
        if isinstance(data, dict):
            aliases = {
                ResourceKind.GPU: ("gpu", "gpu_hours", "gpuquota"),
                ResourceKind.TPU: ("tpu", "tpu_hours", "tpuquota"),
            }[resource]
            candidates = []
            def walk(value):
                if isinstance(value, dict):
                    for key, child in value.items():
                        normalized = str(key).lower().replace("-", "_")
                        if any(alias in normalized for alias in aliases):
                            candidates.append(child)
                        walk(child)
                elif isinstance(value, list):
                    for child in value:
                        walk(child)
            walk(data)
            for item in candidates:
                if isinstance(item, dict):
                    used = item.get("used_hours", item.get("used"))
                    limit = item.get("limit_hours", item.get("limit", item.get("total")))
                    remaining = item.get("remaining_hours", item.get("remaining"))
                    reset = item.get("reset_at", item.get("refresh_at"))
                    if used is not None or limit is not None or remaining is not None:
                        return (
                            float(used) if used is not None else None,
                            float(limit) if limit is not None else None,
                            float(remaining) if remaining is not None else None,
                            reset,
                        )
        label = "GPU" if resource == ResourceKind.GPU else "TPU"
        pattern = re.compile(
            rf"{label}[^\n]*?([0-9]+(?:\.[0-9]+)?)\s*(?:/|of)\s*([0-9]+(?:\.[0-9]+)?)\s*(?:h|hours?)",
            re.IGNORECASE,
        )
        match = pattern.search(raw)
        if match:
            used, limit = float(match.group(1)), float(match.group(2))
            return used, limit, max(0.0, limit - used), None
        return None, None, None, None

    async def discover_capacity(self):
        # Kaggle does not expose a public real-time accelerator availability API.
        return []

    @staticmethod
    def _slug(value: str):
        slug = re.sub(r"[^a-z0-9-]+", "-", value.lower()).strip("-")
        return (slug or "omnigrid-job")[:50]

    @staticmethod
    def _notebook(code: str | None, notebook: dict[str, Any] | None):
        if notebook is not None:
            if not isinstance(notebook, dict) or notebook.get("nbformat") != 4:
                raise ValueError("notebook must be a valid nbformat 4 notebook JSON object.")
            return notebook
        if not isinstance(code, str) or not code.strip():
            raise ValueError("Provide payload.code or payload.notebook.")
        return {
            "cells": [{
                "cell_type": "code", "execution_count": None,
                "metadata": {}, "outputs": [], "source": code.splitlines(keepends=True),
            }],
            "metadata": {"kernelspec": {"display_name": "Python 3", "language": "python", "name": "python3"}},
            "nbformat": 4, "nbformat_minor": 5,
        }

    async def submit(self, workload: WorkloadRequest):
        payload = dict(workload.payload or {})
        code = payload.pop("code", None)
        notebook = payload.pop("notebook", None)
        title = payload.pop("title", f"OMNIGRID {workload.job_id}")
        slug = self._slug(payload.pop("slug", workload.job_id))
        accelerator = payload.pop("accelerator", None)
        if accelerator is None:
            accelerator = (
                "NvidiaTeslaT4" if workload.resource == ResourceKind.GPU
                else "TpuV5E8" if workload.resource == ResourceKind.TPU
                else None
            )
        if accelerator == "none":
            accelerator = None
        if accelerator not in {None, "NvidiaTeslaT4", "TpuV5E8"}:
            raise ValueError("Kaggle accelerator must be none, NvidiaTeslaT4 or TpuV5E8.")
        if workload.resource == ResourceKind.TPU and accelerator != "TpuV5E8":
            raise ValueError("TPU workloads require the TpuV5E8 accelerator.")
        if workload.resource == ResourceKind.GPU and accelerator != "NvidiaTeslaT4":
            raise ValueError("GPU workloads require NvidiaTeslaT4.")
        if workload.resource == ResourceKind.CPU and accelerator is not None:
            raise ValueError("CPU workloads cannot request a Kaggle accelerator.")
        if workload.max_runtime_minutes is None or workload.max_runtime_minutes <= 0:
            raise ValueError("A finite max_runtime_minutes is required.")
        timeout = workload.max_runtime_minutes * 60
        maximum = self.MAX_TPU_SECONDS if accelerator == "TpuV5E8" else self.MAX_GPU_CPU_SECONDS
        if timeout > maximum:
            raise ValueError(f"Kaggle {accelerator or 'CPU/GPU'} run timeout cannot exceed {maximum} seconds.")
        allowed = {
            "enable_internet", "is_private", "dataset_sources", "competition_sources",
            "kernel_sources", "model_sources", "keywords", "docker_image", "kernel_type",
        }
        unknown = set(payload) - allowed
        if unknown:
            raise ValueError(f"Unsupported Kaggle kernel options: {sorted(unknown)}")
        kernel_type = payload.pop("kernel_type", "notebook")
        if kernel_type != "notebook":
            raise ValueError("This adapter currently uploads nbformat 4 notebooks only.")
        is_private = payload.pop("is_private", True)
        enable_internet = payload.pop("enable_internet", False)
        if not isinstance(is_private, bool) or not isinstance(enable_internet, bool):
            raise ValueError("is_private and enable_internet must be boolean values.")
        list_fields = {}
        for field in ("dataset_sources", "competition_sources", "kernel_sources", "model_sources", "keywords"):
            value = payload.pop(field, [])
            if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
                raise ValueError(f"{field} must be a list of strings.")
            list_fields[field] = value
        metadata = {
            "id": f"{self.username}/{slug}", "title": str(title)[:100],
            "code_file": "main.ipynb", "language": "python",
            "kernel_type": kernel_type, "is_private": is_private,
            "enable_gpu": accelerator == "NvidiaTeslaT4",
            "enable_internet": enable_internet,
            **list_fields,
        }
        if "docker_image" in payload:
            metadata["docker_image"] = payload.pop("docker_image")
        notebook_data = self._notebook(code, notebook)
        with tempfile.TemporaryDirectory(prefix="omnigrid-kaggle-") as temp_dir:
            folder = Path(temp_dir)
            (folder / "kernel-metadata.json").write_text(
                json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            (folder / "main.ipynb").write_text(
                json.dumps(notebook_data, ensure_ascii=False), encoding="utf-8"
            )
            args = ["kernels", "push", "-p", temp_dir, "--timeout", str(timeout)]
            if accelerator:
                args.extend(["--accelerator", accelerator])
            stdout, stderr = await self._run(args, cwd=temp_dir, timeout=1800)
        if "kernel push error" in (stdout + stderr).lower():
            raise RuntimeError((stderr or stdout)[:1600])
        ref = f"{self.username}/{slug}"
        self._owned_kernels.add(ref)
        return ExecutionRef(
            provider=self.name, execution_id=ref,
            submitted_at=datetime.now(timezone.utc),
            metadata={"accelerator": accelerator or "none", "timeout_seconds": timeout,
                      "kernel_url": f"https://www.kaggle.com/code/{ref}"},
        )

    async def get_status(self, execution_id: str):
        stdout, _ = await self._run(["kernels", "status", execution_id], timeout=90)
        match = re.search(r"KernelWorkerStatus\.([A-Z_]+)", stdout)
        state = match.group(1).lower() if match else "unknown"
        return ExecutionStatus(execution_id=execution_id, state=state, message=stdout.strip())

    async def get_logs(self, execution_id: str):
        stdout, _ = await self._run(["kernels", "logs", execution_id], timeout=120)
        return stdout

    async def list_kernel_files(self, execution_id: str):
        stdout, _ = await self._run(
            ["kernels", "files", execution_id, "--format", "json"], timeout=120
        )
        try:
            return json.loads(stdout)
        except json.JSONDecodeError:
            return {"raw": stdout}

    async def pull_kernel(self, execution_id: str, destination: str):
        path = Path(destination)
        path.mkdir(parents=True, exist_ok=True)
        stdout, _ = await self._run(
            ["kernels", "pull", execution_id, "-p", str(path), "--metadata"], timeout=300
        )
        return {"path": str(path), "stdout": stdout}

    async def save_kernel_version(self, execution_id: str, destination: str):
        path = Path(destination)
        stdout, _ = await self._run(
            ["kernels", "push", "-p", str(path), "--no-run"], cwd=str(path), timeout=1800
        )
        return {"kernel": execution_id, "stdout": stdout, "executed": False}

    async def cancel(self, execution_id: str):
        # Official CLI exposes status/logs/output but no supported stop command.
        return False

    async def collect_outputs(self, execution_id: str):
        output_dir = tempfile.mkdtemp(prefix="omnigrid-kaggle-output-")
        stdout, _ = await self._run(
            ["kernels", "output", execution_id, "-p", output_dir, "--force"],
            timeout=1800,
        )
        files = [str(path) for path in Path(output_dir).rglob("*") if path.is_file()]
        return {"directory": output_dir, "files": files, "stdout": stdout}

    async def delete_kernel(self, execution_id: str, confirmed: bool = False):
        if not confirmed:
            raise PermissionError("Deleting a Kaggle kernel requires explicit confirmation.")
        if execution_id not in self._owned_kernels:
            raise PermissionError("OMNIGRID may delete only kernels it created unless user intent is separately authorized.")
        stdout, _ = await self._run(["kernels", "delete", execution_id, "-y"], timeout=120)
        self._owned_kernels.discard(execution_id)
        return stdout
