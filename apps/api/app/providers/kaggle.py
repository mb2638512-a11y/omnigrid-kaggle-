"""Gated adapter for pre-approved Kaggle notebook templates."""
import asyncio
import json
import hashlib
import re
import shutil
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

from .base import ExecutionRef, ExecutionStatus, QuotaConfidence, QuotaSnapshot, ResourceKind, WorkloadRequest
from ..config import settings
from ..kaggle_cli import cli
from ..storage import S3ArtifactStore

TEMPLATE_ID = re.compile(r"^[a-z0-9][a-z0-9_-]{1,63}$")
OWNER = re.compile(r"^[A-Za-z0-9_.-]{2,64}$")
KERNEL_REF = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")


class KaggleKernelProvider:
    name = "kaggle"

    def __init__(self, client=cli, store=None):
        self.client = client
        self.store = store

    async def capabilities(self):
        return {
            "submission": "official_cli_kernels_push",
            "status": "official_cli_kernels_status",
            "logs": "official_cli_kernels_logs",
            "outputs": "private_s3_compatible_artifact_store",
            "checkpointing": (
                "signed_upload_and_restore"
                if settings.kaggle_checkpointing_enabled else "disabled"
            ),
            "session_continuation": "reviewed_template_protocol",
            "cancellation": "unsupported_no_verified_stop_command",
            "quota": "read_from_official_cli_when_available",
            "dispatch_enabled": bool(settings.kaggle_dispatch_enabled),
            "auto_dispatch_enabled": bool(settings.kaggle_auto_dispatch_enabled),
        }

    async def discover_capacity(self):
        return []

    async def read_quota(self, resource: ResourceKind):
        unknown = dict(
            provider=self.name,
            account_ref=settings.kaggle_kernel_owner or "configured-account-unverified",
            resource=resource,
            limit_hours=None,
            consumed_hours=None,
            available_hours=None,
            window_resets_at=None,
            observed_at=datetime.now(timezone.utc),
            confidence=QuotaConfidence.UNKNOWN,
            source="kaggle quota unavailable or unparseable",
        )
        if resource == ResourceKind.CPU:
            return QuotaSnapshot(**unknown)
        result = await self.client.run(["quota", "--format", "json"])
        if not result.ok:
            return QuotaSnapshot(**unknown)
        try:
            rows = json.loads(result.stdout)
            if not isinstance(rows, list):
                return QuotaSnapshot(**unknown)
            row = next((item for item in rows
                        if str(item.get("resource", "")).upper() == resource.value.upper()), None)
            if row is None:
                return QuotaSnapshot(**unknown)

            def hours(value):
                if isinstance(value, str):
                    value = value.strip().lower().removesuffix("h").strip()
                number = float(value)
                if not (number >= 0 and number < float("inf")):
                    raise ValueError("quota hours must be finite and non-negative")
                return number

            refresh = row.get("refreshAt")
            if not isinstance(refresh, str) or not refresh:
                return QuotaSnapshot(**unknown)
            refresh_at = datetime.fromisoformat(refresh.replace("Z", "+00:00"))
            if refresh_at.tzinfo is None or refresh_at <= datetime.now(timezone.utc):
                return QuotaSnapshot(**unknown)
            total_hours = hours(row["total"])
            used_hours = hours(row["used"])
            remaining_hours = hours(row["remaining"])
            if (
                used_hours > total_hours
                or remaining_hours > total_hours
                or abs((used_hours + remaining_hours) - total_hours) > 0.05
            ):
                return QuotaSnapshot(**unknown)
            return QuotaSnapshot(
                provider=self.name,
                account_ref=settings.kaggle_kernel_owner or "configured-account",
                resource=resource,
                limit_hours=total_hours,
                consumed_hours=used_hours,
                available_hours=remaining_hours,
                window_resets_at=refresh_at,
                observed_at=datetime.now(timezone.utc),
                confidence=QuotaConfidence.VERIFIED,
                source="official kaggle quota --format json",
            )
        except (ValueError, TypeError, KeyError, json.JSONDecodeError):
            return QuotaSnapshot(**unknown)

    def _prepare_template(self, workload):
        if not settings.kaggle_kernel_template_root:
            raise RuntimeError("KAGGLE_KERNEL_TEMPLATE_ROOT is not configured")
        owner = settings.kaggle_kernel_owner or ""
        if not OWNER.fullmatch(owner):
            raise RuntimeError("KAGGLE_KERNEL_OWNER is missing or invalid")
        template_id = getattr(workload, "template_id", None)
        if not template_id or not TEMPLATE_ID.fullmatch(template_id):
            raise ValueError("A valid pre-approved template_id is required")
        root = Path(settings.kaggle_kernel_template_root).expanduser().resolve(strict=True)
        template = (root / template_id).resolve(strict=True)
        if root not in template.parents or not template.is_dir():
            raise ValueError("Template must be a directory inside the configured root")
        if any(p.is_symlink() for p in template.rglob("*")):
            raise ValueError("Symlinks are not allowed in provider templates")
        if sum(p.stat().st_size for p in template.rglob("*") if p.is_file()) > 50 * 1024 * 1024:
            raise ValueError("Template exceeds the 50 MiB safety limit")
        meta_file = template / "kernel-metadata.json"
        if not meta_file.is_file():
            raise ValueError("Template is missing kernel-metadata.json")
        metadata = json.loads(meta_file.read_text(encoding="utf-8"))
        code_file = metadata.get("code_file")
        if not isinstance(code_file, str) or not code_file:
            raise ValueError("Kernel metadata must specify code_file")
        code_path = (template / code_file).resolve(strict=True)
        if template not in code_path.parents or not code_path.is_file():
            raise ValueError("code_file must resolve inside the approved template")
        total_runtime = workload.total_runtime_minutes or workload.max_runtime_minutes
        remaining_runtime = workload.remaining_runtime_minutes or total_runtime
        needs_checkpoint_protocol = bool(
            workload.checkpoint_uri
            or (remaining_runtime and workload.max_runtime_minutes
                and remaining_runtime > workload.max_runtime_minutes)
        )
        if needs_checkpoint_protocol:
            if not settings.kaggle_checkpointing_enabled:
                raise ValueError("Multi-session Kaggle workloads require checkpointing to be enabled")
            if metadata.get("enable_internet") is not True:
                raise ValueError("Multi-session workloads require an approved internet-enabled template")
            template_source = code_path.read_text(encoding="utf-8", errors="replace")
            required_protocol = (
                "OmniGridRuntime", "restore_checkpoint",
                "prepare_continuation", "mark_completed",
            )
            if any(marker not in template_source for marker in required_protocol):
                raise ValueError("Long-running template must implement the OMNIGRID checkpoint continuation protocol")
        checkpoint_download_url = None
        checkpoint_upload = None
        checkpoint_uri = workload.checkpoint_uri
        artifact_store = self.store
        checkpointing_required = bool(
            settings.kaggle_checkpointing_enabled
            and (
                workload.checkpoint_uri
                or (remaining_runtime and workload.max_runtime_minutes
                    and remaining_runtime > workload.max_runtime_minutes)
            )
        )
        if workload.checkpoint_uri:
            if metadata.get("enable_internet") is not True:
                raise ValueError("Checkpoint restore requires an operator-approved internet-enabled template")
            artifact_store = artifact_store or S3ArtifactStore()
            checkpoint_download_url = artifact_store.presign_download(
                workload.checkpoint_uri, expires_in=3600
            )
        if checkpointing_required:
            if metadata.get("enable_internet") is not True:
                raise ValueError("Checkpoint upload requires an operator-approved internet-enabled template")
            artifact_store = artifact_store or S3ArtifactStore()
            if checkpoint_uri:
                parsed_checkpoint = urlparse(checkpoint_uri)
                if parsed_checkpoint.scheme != "s3" or parsed_checkpoint.netloc != settings.artifact_s3_bucket:
                    raise ValueError("Checkpoint URI must reference the configured artifact bucket")
                checkpoint_key = parsed_checkpoint.path.lstrip("/")
            else:
                checkpoint_key = f"kaggle/jobs/{workload.job_id}/checkpoints/latest.bin"
            checkpoint_upload = artifact_store.presign_upload(
                checkpoint_key, expires_in=settings.kaggle_checkpoint_upload_ttl_seconds
            )
            checkpoint_uri = checkpoint_upload["uri"]
        temp = tempfile.TemporaryDirectory(prefix="omnigrid-kaggle-")
        workdir = Path(temp.name) / "kernel"
        shutil.copytree(template, workdir)
        runtime_source = root / "runtime" / "omnigrid_runtime.py"
        if runtime_source.is_file() and not runtime_source.is_symlink():
            if runtime_source.stat().st_size > 1024 * 1024:
                temp.cleanup()
                raise ValueError("OMNIGRID Kaggle runtime helper exceeds the 1 MiB limit")
            shutil.copy2(runtime_source, workdir / "omnigrid_runtime.py")
        job_part = re.sub(r"[^a-f0-9]", "", workload.job_id.lower())[:8]
        attempt_part = hashlib.sha256(workload.idempotency_key.encode()).hexdigest()[:12]
        slug = f"omnigrid-{job_part}-{attempt_part}"
        kernel_ref = f"{owner}/{slug}"
        metadata["id"] = kernel_ref
        metadata["title"] = f"OMNIGRID {slug}"
        metadata["is_private"] = True
        (workdir / "kernel-metadata.json").write_text(
            json.dumps(metadata, indent=2), encoding="utf-8"
        )
        payload = workload.payload or {}
        payload_bytes = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        if len(payload_bytes) > 16384:
            temp.cleanup()
            raise ValueError("Workload parameter payload exceeds the 16 KiB limit")
        job_context = {
            "schema_version": 1,
            "job_id": workload.job_id,
            "resource": workload.resource.value,
            "max_runtime_minutes": workload.max_runtime_minutes,
            "total_runtime_minutes": total_runtime,
            "remaining_runtime_minutes": workload.remaining_runtime_minutes or total_runtime,
            "max_cost_usd": workload.max_cost_usd,
            "checkpoint_uri": checkpoint_uri,
            "checkpoint_download_url": checkpoint_download_url,
            "checkpoint_upload": checkpoint_upload,
            "checkpointing_enabled": checkpoint_upload is not None,
            "checkpoint_interval_seconds": max(30, min(settings.kaggle_checkpoint_interval_seconds, 3600)),
            "checkpoint_max_file_bytes": settings.artifact_max_file_bytes,
            "template_id": template_id,
            "parameters": payload,
            "output_prefix": f"kaggle/{kernel_ref}/outputs",
        }
        (workdir / "omnigrid-job.json").write_text(
            json.dumps(job_context, indent=2), encoding="utf-8"
        )
        return temp, kernel_ref, workdir

    def validate_workload(self, workload: WorkloadRequest):
        """Validate template, checkpoint access and job context without contacting Kaggle."""
        temp, _, _ = self._prepare_template(workload)
        temp.cleanup()
        return True

    async def submit(self, workload: WorkloadRequest):
        if not settings.kaggle_dispatch_enabled:
            raise RuntimeError("Kaggle dispatch is disabled by server configuration")
        if not self.client.executable or not self.client.configured():
            raise RuntimeError("Kaggle CLI or server-side credentials are unavailable")
        if not isinstance(workload.max_runtime_minutes, int) or workload.max_runtime_minutes <= 0:
            raise ValueError("A finite positive runtime limit is required")
        cap = settings.kaggle_max_tpu_minutes if workload.resource == ResourceKind.TPU else settings.kaggle_max_cpu_gpu_minutes
        if workload.max_runtime_minutes > cap:
            raise ValueError("Runtime exceeds configured provider safety cap")
        if not workload.idempotency_key:
            raise ValueError("Provider idempotency key is required")
        temp, kernel_ref, workdir = self._prepare_template(workload)
        try:
            # Reconcile first so a retry after a lost submit response does not
            # push a second version for the same provider idempotency key.
            prior = await self.client.run(["kernels", "status", kernel_ref])
            if prior.ok:
                context = json.loads((workdir / "omnigrid-job.json").read_text(encoding="utf-8"))
                return ExecutionRef(
                    self.name, kernel_ref, datetime.now(timezone.utc),
                    metadata={
                        "checkpoint_uri": context.get("checkpoint_uri"),
                        "session_runtime_minutes": workload.max_runtime_minutes,
                        "total_runtime_minutes": context.get("total_runtime_minutes"),
                        "remaining_runtime_minutes": context.get("remaining_runtime_minutes"),
                        "checkpointing_enabled": context.get("checkpointing_enabled", False),
                    },
                )
            prior_error = (prior.stderr or prior.stdout).lower()
            if not any(marker in prior_error for marker in ("not found", "404", "does not exist")):
                raise RuntimeError("Unable to reconcile prior Kaggle submission; refusing duplicate push.")
            args = ["kernels", "push", "--path", str(workdir),
                    "--timeout", str(workload.max_runtime_minutes * 60)]
            if workload.resource == ResourceKind.GPU:
                if not settings.kaggle_gpu_accelerator:
                    raise RuntimeError("KAGGLE_GPU_ACCELERATOR must be configured explicitly")
                args += ["--accelerator", settings.kaggle_gpu_accelerator]
            if workload.resource == ResourceKind.TPU:
                if not settings.kaggle_tpu_accelerator:
                    raise RuntimeError("KAGGLE_TPU_ACCELERATOR must be configured explicitly")
                args += ["--accelerator", settings.kaggle_tpu_accelerator]
            result = await self.client.run(args, timeout=settings.kaggle_command_timeout_seconds)
            if not result.ok:
                raise RuntimeError((result.stderr or result.stdout or "Kaggle submission failed")[-4000:])
            context = json.loads((workdir / "omnigrid-job.json").read_text(encoding="utf-8"))
            return ExecutionRef(
                self.name,
                kernel_ref,
                datetime.now(timezone.utc),
                metadata={
                    "checkpoint_uri": context.get("checkpoint_uri"),
                    "session_runtime_minutes": workload.max_runtime_minutes,
                    "total_runtime_minutes": context.get("total_runtime_minutes"),
                    "remaining_runtime_minutes": context.get("remaining_runtime_minutes"),
                    "checkpointing_enabled": context.get("checkpointing_enabled", False),
                },
            )
        finally:
            temp.cleanup()

    async def get_status(self, execution_id: str):
        if not KERNEL_REF.fullmatch(execution_id):
            raise ValueError("Invalid Kaggle kernel reference")
        result = await self.client.run(["kernels", "status", execution_id])
        if not result.ok:
            return ExecutionStatus(execution_id, "unknown", message=(result.stderr or result.stdout)[-2000:])
        text = (result.stdout + " " + result.stderr).lower()
        state = next((s for s in ("queued", "running", "completed", "complete", "failed", "error")
                      if re.search(r"\b" + s + r"\b", text)), "unknown")
        state = {"complete": "completed", "error": "failed"}.get(state, state)
        return ExecutionStatus(execution_id, state, message=(result.stdout or result.stderr)[-2000:])

    async def get_logs(self, execution_id: str):
        if not KERNEL_REF.fullmatch(execution_id):
            raise ValueError("Invalid Kaggle kernel reference")
        result = await self.client.run(["kernels", "logs", execution_id])
        if not result.ok:
            raise RuntimeError((result.stderr or result.stdout)[-2000:])
        return result.stdout

    async def cancel(self, execution_id: str):
        # Deleting a kernel is destructive and is not equivalent to stopping a run.
        return False

    async def collect_outputs_with_control(self, execution_id: str):
        """Download outputs, parse the trusted runtime control manifest, then persist artifacts."""
        if not KERNEL_REF.fullmatch(execution_id):
            raise ValueError("Invalid Kaggle kernel reference")
        store = self.store or S3ArtifactStore()
        with tempfile.TemporaryDirectory(prefix="omnigrid-kaggle-output-") as output_dir:
            result = await self.client.run(
                ["kernels", "output", execution_id, "--path", output_dir, "--force"],
                timeout=max(300, settings.kaggle_command_timeout_seconds),
            )
            if not result.ok:
                raise RuntimeError((result.stderr or result.stdout or "Kaggle output download failed")[-3000:])
            control = None
            checkpoint = None
            control_path = Path(output_dir) / "omnigrid-control.json"
            checkpoint_path = Path(output_dir) / "omnigrid-checkpoint.json"
            if control_path.is_file() and not control_path.is_symlink():
                if control_path.stat().st_size > 16384:
                    raise ValueError("OMNIGRID control manifest exceeds the 16 KiB limit")
                try:
                    candidate = json.loads(control_path.read_text(encoding="utf-8"))
                    if (isinstance(candidate, dict)
                            and candidate.get("schema_version") == 1
                            and candidate.get("status") in {"checkpointed", "completed", "budget_exhausted"}):
                        control = candidate
                except (ValueError, OSError):
                    control = None
            if checkpoint_path.is_file() and not checkpoint_path.is_symlink():
                if checkpoint_path.stat().st_size > 16384:
                    raise ValueError("OMNIGRID checkpoint manifest exceeds the 16 KiB limit")
                try:
                    candidate = json.loads(checkpoint_path.read_text(encoding="utf-8"))
                    if (isinstance(candidate, dict)
                            and candidate.get("schema_version") == 1
                            and isinstance(candidate.get("checkpoint_uri"), str)):
                        checkpoint = candidate
                except (ValueError, OSError):
                    checkpoint = None
            prefix = f"kaggle/{execution_id}/outputs"
            artifacts = await asyncio.to_thread(store.upload_directory, output_dir, prefix)
            return {"artifacts": artifacts, "control": control, "checkpoint": checkpoint}

    async def collect_outputs(self, execution_id: str):
        result = await self.collect_outputs_with_control(execution_id)
        return result["artifacts"]
