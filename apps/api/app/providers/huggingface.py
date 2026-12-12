"""Hugging Face Jobs adapter using the official huggingface_hub Python API.

Credentials are supplied per connected account. No global login or token persistence.
Paid job creation requires explicit approval and a finite budget.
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


class HuggingFaceJobsProvider:
    name = "huggingface_jobs"

    @staticmethod
    def _seconds(value: int | str) -> int:
        if isinstance(value, bool):
            raise ValueError("timeout must be a positive number of seconds or duration string.")
        if isinstance(value, int):
            seconds = value
        elif isinstance(value, str):
            match = re.fullmatch(r"([1-9][0-9]*)(s|m|h|d)", value.strip().lower())
            if not match:
                raise ValueError("timeout string must use s, m, h, or d units.")
            amount = int(match.group(1))
            seconds = amount * {"s": 1, "m": 60, "h": 3600, "d": 86400}[match.group(2)]
        else:
            raise ValueError("timeout must be integer seconds or a duration string.")
        if seconds <= 0:
            raise ValueError("timeout must be positive.")
        return seconds

    def __init__(self, token: str, namespace: str | None = None, sdk: Any = None):
        if not token:
            raise ValueError("A user-authorized Hugging Face token is required.")
        self.token = token
        self.namespace = namespace
        self._sdk = sdk

    def _client(self):
        if self._sdk is None:
            try:
                import huggingface_hub as sdk
            except ImportError as exc:
                raise RuntimeError("Install huggingface_hub to enable Hugging Face Jobs.") from exc
            self._sdk = sdk
        return self._sdk

    async def capabilities(self):
        return {
            "jobs": True, "hardware_discovery": True, "status": True,
            "logs": True, "metrics": True, "cancel": True, "rerun": True,
            "volumes": True, "expose_ports": True, "ssh": True,
            "scheduled_jobs": ["create", "inspect", "suspend", "resume", "delete", "trigger"],
            "job_management": ["list", "inspect", "logs", "metrics", "cancel", "rerun", "update_exposed_ports", "update_labels"],
            "quota_balance": "not exposed by this adapter",
            "billing": "pay_as_you_go_positive_credit_balance_required",
            "native_options": [
                "flavor", "timeout", "scheduling_timeout", "attempts", "env",
                "secrets", "volumes", "namespace", "labels", "expose",
                "expose_public", "ssh", "network_group", "network_aliases",
            ],
        }

    @staticmethod
    def _field(obj: Any, name: str, default=None):
        if isinstance(obj, dict):
            return obj.get(name, default)
        return getattr(obj, name, default)

    @staticmethod
    def _leading_number(value: Any) -> float | None:
        if value is None:
            return None
        match = re.match(r"\\s*([0-9]+(?:\\.[0-9]+)?)", str(value))
        return float(match.group(1)) if match else None

    async def discover_capacity(self):
        sdk = self._client()
        rows = await asyncio.to_thread(sdk.list_jobs_hardware, token=self.token)
        offers = []
        for row in rows:
            name = self._field(row, "name") or self._field(row, "id")
            if not name:
                continue
            availability = self._field(row, "availability", "unknown")
            accelerator_info = self._field(row, "accelerator")
            accelerator_model = self._field(accelerator_info, "model") if accelerator_info else None
            if not accelerator_model and accelerator_info:
                accelerator_model = str(accelerator_info)
            resource = (
                ResourceKind.TPU if accelerator_model and "tpu" in str(accelerator_model).lower()
                else ResourceKind.GPU if accelerator_model else ResourceKind.CPU
            )
            cpu = self._leading_number(self._field(row, "cpu"))
            ram = self._leading_number(self._field(row, "ram"))
            unit_cost = self._field(row, "unit_cost_usd")
            unit_label = self._field(row, "unit_label", "minute")
            cost_per_hour = None
            if unit_cost is not None:
                cost_per_hour = float(unit_cost) * (60 if unit_label == "minute" else 1)
            offers.append(CapacityOffer(
                provider=self.name, resource=resource,
                accelerator=str(accelerator_model) if accelerator_model else None,
                cpu_cores=cpu, memory_gib=ram, accelerator_memory_gib=None,
                region=None, available=availability == "available",
                observed_at=datetime.now(timezone.utc),
                limitations=(f"availability:{availability}",),
                cost_per_hour_usd=cost_per_hour,
            ))
        return offers

    async def read_quota(self, resource: ResourceKind):
        return QuotaSnapshot(
            provider=self.name, account_ref=self.namespace or "connected-user",
            resource=resource, limit_hours=None, consumed_hours=None,
            available_hours=None, window_resets_at=None,
            observed_at=datetime.now(timezone.utc), confidence=QuotaConfidence.UNKNOWN,
            source="Hugging Face Jobs SDK does not expose a verified remaining-credit quota snapshot here.",
        )

    async def submit(self, workload: WorkloadRequest) -> ExecutionRef:
        payload = dict(workload.payload or {})
        approved = payload.pop("paid_compute_approved", False)
        if approved is not True:
            raise PermissionError("Explicit paid-compute approval is required for Hugging Face Jobs.")
        if workload.max_cost_usd is None or workload.max_cost_usd <= 0:
            raise ValueError("A positive finite max_cost_usd budget is required.")
        image = payload.pop("image", "python:3.12")
        command = payload.pop("command", None)
        if not isinstance(command, list) or not command or not all(isinstance(x, str) for x in command):
            raise ValueError("payload.command must be a non-empty list of strings.")
        allowed = {
            "flavor", "timeout", "scheduling_timeout", "attempts", "env",
            "secrets", "volumes", "namespace", "labels", "expose",
            "expose_public", "ssh", "network_group", "network_aliases",
        }
        unknown = set(payload) - allowed
        if unknown:
            raise ValueError(f"Unsupported Hugging Face job options: {sorted(unknown)}")
        runtime_seconds = workload.max_runtime_minutes * 60 if workload.max_runtime_minutes else None
        if runtime_seconds is None:
            raise ValueError("A finite max_runtime_minutes is required.")
        payload["timeout"] = min(self._seconds(payload.get("timeout", runtime_seconds)), runtime_seconds)
        if "scheduling_timeout" in payload:
            payload["scheduling_timeout"] = self._seconds(payload["scheduling_timeout"])
            if not 5 <= payload["scheduling_timeout"] <= 86400:
                raise ValueError("scheduling_timeout must be between 5 seconds and 1 day.")
        if self.namespace and "namespace" not in payload:
            payload["namespace"] = self.namespace
        sdk = self._client()
        job = await asyncio.to_thread(
            sdk.run_job, image=image, command=command, token=self.token, **payload
        )
        return ExecutionRef(
            provider=self.name, execution_id=str(job.id),
            submitted_at=datetime.now(timezone.utc),
            metadata={"url": getattr(job, "url", None), "flavor": payload.get("flavor")},
        )

    async def get_status(self, execution_id: str):
        job = await asyncio.to_thread(
            self._client().inspect_job, job_id=execution_id, token=self.token
        )
        status = getattr(job, "status", None)
        stage = getattr(status, "stage", "UNKNOWN")
        message = getattr(status, "message", None)
        return ExecutionStatus(execution_id=execution_id, state=str(stage).lower(),
                               message=message)

    async def get_logs(self, execution_id: str):
        logs = await asyncio.to_thread(
            lambda: list(self._client().fetch_job_logs(job_id=execution_id, token=self.token))
        )
        return "\n".join(str(item) for item in logs)

    async def get_metrics(self, execution_id: str):
        rows = await asyncio.to_thread(
            lambda: list(self._client().fetch_job_metrics(job_id=execution_id, token=self.token))
        )
        return rows

    async def cancel(self, execution_id: str):
        result = await asyncio.to_thread(
            self._client().cancel_job, job_id=execution_id, token=self.token
        )
        return result is not False

    async def rerun(self, execution_id: str):
        job = await asyncio.to_thread(
            self._client().rerun_job, job_id=execution_id, token=self.token
        )
        return {"execution_id": str(job.id), "url": getattr(job, "url", None)}

    async def list_jobs(self, status: str | list[str] | None = None):
        rows = await asyncio.to_thread(
            lambda: list(self._client().list_jobs(status=status, namespace=self.namespace, token=self.token))
        )
        return rows

    async def update_exposed_ports(self, execution_id: str,
                                   expose: list[int] | None = None,
                                   expose_public: list[int] | None = None):
        return await asyncio.to_thread(
            self._client().update_job_expose,
            job_id=execution_id, expose=expose, expose_public=expose_public,
            namespace=self.namespace, token=self.token,
        )

    async def update_labels(self, execution_id: str, labels: dict[str, str]):
        return await asyncio.to_thread(
            self._client().update_job_labels,
            job_id=execution_id, labels=labels,
            namespace=self.namespace, token=self.token,
        )

    async def create_scheduled_job(self, workload: WorkloadRequest):
        payload = dict(workload.payload or {})
        approved = payload.pop("paid_compute_approved", False)
        if approved is not True:
            raise PermissionError("Explicit paid-compute approval is required for scheduled jobs.")
        schedule = payload.pop("schedule", None)
        max_runs = payload.pop("max_runs_per_month", None)
        run_cost = payload.pop("estimated_run_cost_usd", None)
        if not isinstance(schedule, str) or not schedule.strip():
            raise ValueError("A provider-native schedule or CRON expression is required.")
        if workload.max_runtime_minutes is None or workload.max_runtime_minutes <= 0:
            raise ValueError("A finite max_runtime_minutes per scheduled run is required.")
        if not isinstance(max_runs, int) or max_runs < 1:
            raise ValueError("max_runs_per_month is required to bound recurring spend.")
        if run_cost is None or workload.max_cost_usd is None or workload.max_cost_usd <= 0:
            raise ValueError("Per-run estimate and monthly max_cost_usd ceiling are required.")
        if float(run_cost) < 0 or float(run_cost) * max_runs > workload.max_cost_usd:
            raise ValueError("Recurring schedule estimate exceeds the monthly spend ceiling.")
        image = payload.pop("image", "python:3.12")
        command = payload.pop("command", None)
        if not isinstance(command, list) or not command or not all(isinstance(x, str) for x in command):
            raise ValueError("payload.command must be a non-empty list of strings.")
        allowed = {
            "suspend", "concurrency", "flavor", "timeout", "scheduling_timeout",
            "attempts", "env", "secrets", "volumes", "namespace", "labels",
            "expose", "expose_public", "resource_group_id",
        }
        unknown = set(payload) - allowed
        if unknown:
            raise ValueError(f"Unsupported Hugging Face scheduled-job options: {sorted(unknown)}")
        payload["timeout"] = min(
            self._seconds(payload.get("timeout", workload.max_runtime_minutes * 60)),
            workload.max_runtime_minutes * 60,
        )
        if "scheduling_timeout" in payload:
            payload["scheduling_timeout"] = self._seconds(payload["scheduling_timeout"])
            if not 5 <= payload["scheduling_timeout"] <= 86400:
                raise ValueError("scheduling_timeout must be between 5 seconds and 1 day.")
        if self.namespace and "namespace" not in payload:
            payload["namespace"] = self.namespace
        job = await asyncio.to_thread(
            self._client().create_scheduled_job,
            image=image, command=command, schedule=schedule,
            token=self.token, **payload,
        )
        return {"scheduled_job_id": str(job.id), "url": getattr(job, "url", None),
                "schedule": schedule, "max_runs_per_month": max_runs,
                "monthly_budget_usd": workload.max_cost_usd}

    async def inspect_scheduled_job(self, scheduled_job_id: str):
        return await asyncio.to_thread(
            self._client().inspect_scheduled_job,
            scheduled_job_id=scheduled_job_id, namespace=self.namespace, token=self.token,
        )

    async def suspend_scheduled_job(self, scheduled_job_id: str):
        return await asyncio.to_thread(
            self._client().suspend_scheduled_job,
            scheduled_job_id=scheduled_job_id, namespace=self.namespace, token=self.token,
        )

    @staticmethod
    def _require_recurring_budget(approved: bool, estimated_run_cost_usd: float | None,
                                 remaining_runs: int | None, max_cost_usd: float | None):
        if approved is not True:
            raise PermissionError("Recurring paid compute requires explicit approval.")
        if estimated_run_cost_usd is None or remaining_runs is None or remaining_runs < 1:
            raise ValueError("A per-run estimate and remaining run count are required.")
        if max_cost_usd is None or max_cost_usd <= 0:
            raise ValueError("A positive remaining max_cost_usd ceiling is required.")
        if float(estimated_run_cost_usd) < 0 or float(estimated_run_cost_usd) * remaining_runs > max_cost_usd:
            raise ValueError("Remaining scheduled-job estimate exceeds the approved budget.")

    async def resume_scheduled_job(self, scheduled_job_id: str,
                                   paid_compute_approved: bool = False,
                                   estimated_run_cost_usd: float | None = None,
                                   remaining_runs: int | None = None,
                                   max_cost_usd: float | None = None):
        self._require_recurring_budget(paid_compute_approved, estimated_run_cost_usd,
                                       remaining_runs, max_cost_usd)
        return await asyncio.to_thread(
            self._client().resume_scheduled_job,
            scheduled_job_id=scheduled_job_id, namespace=self.namespace, token=self.token,
        )

    async def delete_scheduled_job(self, scheduled_job_id: str, confirmed: bool = False):
        if not confirmed:
            raise PermissionError("Deleting a scheduled job requires explicit confirmation.")
        return await asyncio.to_thread(
            self._client().delete_scheduled_job,
            scheduled_job_id=scheduled_job_id, namespace=self.namespace, token=self.token,
        )

    async def trigger_scheduled_job(self, scheduled_job_id: str,
                                    paid_compute_approved: bool = False,
                                    estimated_run_cost_usd: float | None = None,
                                    remaining_runs: int | None = None,
                                    max_cost_usd: float | None = None):
        self._require_recurring_budget(paid_compute_approved, estimated_run_cost_usd,
                                       remaining_runs, max_cost_usd)
        return await asyncio.to_thread(
            self._client().trigger_scheduled_job,
            scheduled_job_id=scheduled_job_id, namespace=self.namespace, token=self.token,
        )

    async def collect_outputs(self, execution_id: str):
        # Jobs outputs are normally retrieved from explicitly mounted HF Buckets.
        # Automatic collection is not inferred without a configured bucket mapping.
        return []
