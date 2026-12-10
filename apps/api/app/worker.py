"""Leased Kaggle scheduler and transactional outbox reconciler.

Automatic execution is opt-in and remains quota-, template-, runtime- and
zero-dollar-budget-gated. Unknown provider state never becomes free capacity.
"""
import argparse
import asyncio
import os
import socket
from uuid import uuid4

from .config import settings
from .db import (
    acknowledge_outbox_event,
    acquire_scheduler_lease,
    audit,
    claim_outbox_events,
    claim_execution_attempt,
    create_execution_attempt,
    finish_execution_attempt,
    get_job,
    heartbeat_worker,
    list_execution_attempts,
    list_jobs,
    mark_execution_attempt_submitted,
    mark_execution_attempt_running,
    mark_worker_offline,
    release_scheduler_lease,
    renew_scheduler_lease,
    retry_outbox_event,
)
from .providers.base import ResourceKind, WorkloadRequest
from .providers.kaggle import KaggleKernelProvider

LEASE_NAME = "omnigrid-scheduler"
WORKER_ID = f"{os.getenv('OMNIGRID_WORKER_ID') or socket.gethostname()}-{uuid4().hex[:8]}"


async def reconcile_active_attempts(holder_id: str, batch_size: int = 50) -> dict:
    """Refresh active Kaggle kernels and atomically queue checkpointed continuations."""
    summary = {"examined": 0, "running": 0, "completed": 0, "continued": 0, "failed": 0, "errors": 0}
    if not settings.kaggle_dispatch_enabled:
        return summary
    provider = KaggleKernelProvider()
    for job in list_jobs(200):
        if job["state"] != "running" or summary["examined"] >= max(1, min(batch_size, 100)):
            continue
        if not renew_scheduler_lease(LEASE_NAME, holder_id, ttl_seconds=120):
            break
        attempts = list_execution_attempts(job["id"])
        attempt = next((item for item in attempts if item["status"] in {"submitted", "running"}), None)
        if not attempt or not attempt.get("provider_execution_id"):
            continue
        summary["examined"] += 1
        try:
            status = await provider.get_status(attempt["provider_execution_id"])
            if status.state == "running":
                mark_execution_attempt_running(attempt["id"])
                summary["running"] += 1
                continue
            if status.state == "failed":
                result_data = attempt.get("result") or {}
                try:
                    collected = await provider.collect_outputs_with_control(
                        attempt["provider_execution_id"]
                    )
                    result_data["artifacts"] = collected["artifacts"]
                    result_data["control"] = collected.get("control")
                    result_data["checkpoint"] = collected.get("checkpoint")
                except Exception as exc:
                    result_data["artifact_collection_error"] = str(exc)[:1000]
                remaining = int(result_data.get("remaining_runtime_minutes") or 0)
                expected_checkpoint = result_data.get("checkpoint_uri")
                checkpoint = result_data.get("checkpoint") or {}
                control = result_data.get("control") or {}
                if control.get("status") == "completed":
                    finish_execution_attempt(
                        attempt["id"], "succeeded", result=result_data,
                    )
                    summary["completed"] += 1
                    continue
                checkpoint_uri = (
                    control.get("checkpoint_uri")
                    if control.get("status") == "checkpointed"
                    else checkpoint.get("checkpoint_uri")
                )
                checkpoint_job_id = checkpoint.get("job_id") or control.get("job_id")
                if (control.get("status") != "budget_exhausted"
                        and settings.kaggle_checkpointing_enabled and remaining > 0
                        and expected_checkpoint and checkpoint_uri == expected_checkpoint
                        and checkpoint_job_id == job["id"]):
                    finish_execution_attempt(
                        attempt["id"], "failed",
                        error_message=status.message or "Kaggle session failed after saving a checkpoint.",
                        result=result_data, job_state_override="queued",
                    )
                    summary["continued"] += 1
                    audit("scheduler.kaggle.failed_session_recovered", job["id"], {
                        "attempt_id": attempt["id"],
                        "remaining_runtime_minutes": remaining,
                        "checkpoint_uri": expected_checkpoint,
                    }, actor=holder_id)
                else:
                    finish_execution_attempt(
                        attempt["id"], "failed",
                        error_message=status.message or "Kaggle kernel failed.",
                        result=result_data,
                    )
                    summary["failed"] += 1
                continue
            if status.state != "completed":
                continue

            result_data = attempt.get("result") or {}
            try:
                collected = await provider.collect_outputs_with_control(
                    attempt["provider_execution_id"]
                )
                result_data["artifacts"] = collected["artifacts"]
                control = collected.get("control")
                result_data["control"] = control
                result_data["checkpoint"] = collected.get("checkpoint")
                result_data.pop("artifact_collection_error", None)
            except Exception as exc:
                control = None
                result_data["artifact_collection_error"] = str(exc)[:1000]

            remaining = int(result_data.get("remaining_runtime_minutes") or 0)
            expected_checkpoint = result_data.get("checkpoint_uri")
            control_status = control.get("status") if isinstance(control, dict) else None
            control_checkpoint = control.get("checkpoint_uri") if isinstance(control, dict) else None

            checkpoint = result_data.get("checkpoint") or {}
            checkpoint_uri = (
                control_checkpoint if control_status == "checkpointed"
                else checkpoint.get("checkpoint_uri")
            )
            checkpoint_job_id = checkpoint.get("job_id") or (
                control.get("job_id") if isinstance(control, dict) else None
            )
            has_verified_checkpoint = bool(
                remaining > 0 and expected_checkpoint
                and checkpoint_uri == expected_checkpoint
                and checkpoint_job_id == job["id"]
                and settings.kaggle_checkpointing_enabled
            )
            if control_status == "checkpointed" or (
                control_status not in {"completed", "budget_exhausted"}
                and remaining > 0 and has_verified_checkpoint
            ):
                if has_verified_checkpoint:
                    finish_execution_attempt(
                        attempt["id"], "succeeded", result=result_data,
                        job_state_override="queued",
                    )
                    summary["continued"] += 1
                    audit("scheduler.kaggle.checkpointed", job["id"], {
                        "attempt_id": attempt["id"],
                        "remaining_runtime_minutes": remaining,
                        "checkpoint_uri": expected_checkpoint,
                    }, actor=holder_id)
                else:
                    finish_execution_attempt(
                        attempt["id"], "failed",
                        error_message="Checkpoint manifest or remaining runtime could not be verified.",
                        result=result_data,
                    )
                    summary["failed"] += 1
                continue

            if control_status == "budget_exhausted":
                finish_execution_attempt(
                    attempt["id"], "failed",
                    error_message="Kaggle session ended before the logical workload completed; runtime budget is exhausted.",
                    result=result_data,
                )
                summary["failed"] += 1
                continue

            if remaining > 0 and control_status != "completed":
                finish_execution_attempt(
                    attempt["id"], "failed",
                    error_message="Long-running Kaggle template ended without a valid continuation or completion manifest.",
                    result=result_data,
                )
                summary["failed"] += 1
                continue

            finish_execution_attempt(
                attempt["id"], "succeeded", result=result_data,
            )
            summary["completed"] += 1
        except Exception as exc:
            summary["errors"] += 1
            audit("scheduler.kaggle.reconcile_error", job["id"], {
                "attempt_id": attempt["id"], "error": str(exc)[:1000],
            }, actor=holder_id)
    return summary


async def dispatch_queued_jobs(holder_id: str, batch_size: int = 10) -> dict:
    """Submit only approved GPU/TPU sessions against verified quota."""
    enabled = settings.kaggle_dispatch_enabled and settings.kaggle_auto_dispatch_enabled
    summary = {"enabled": enabled, "examined": 0, "submitted": 0, "blocked": 0, "errors": 0}
    if not enabled:
        return summary

    provider = KaggleKernelProvider()
    if not provider.client.executable or not provider.client.configured():
        summary["blocked"] = 1
        return summary
    if not settings.kaggle_kernel_template_root or not settings.kaggle_kernel_owner:
        summary["blocked"] = 1
        return summary

    quota_cache = {}
    candidates = [job for job in list_jobs(200) if job["state"] == "queued"]
    for job in candidates[:max(1, min(batch_size, 50))]:
        if not renew_scheduler_lease(LEASE_NAME, holder_id, ttl_seconds=120):
            break
        summary["examined"] += 1
        resource_value = job.get("resource")
        if resource_value not in {"cpu", "gpu", "tpu"}:
            summary["blocked"] += 1
            audit("scheduler.dispatch_blocked", job["id"], {
                "reason": "unsupported_kaggle_resource", "resource": resource_value,
            }, actor=holder_id)
            continue
        resource = ResourceKind(resource_value)
        total_runtime = job.get("max_runtime_minutes")
        max_session = (
            settings.kaggle_max_tpu_minutes
            if resource == ResourceKind.TPU
            else settings.kaggle_max_cpu_gpu_minutes
        )
        if not isinstance(total_runtime, int) or total_runtime <= 0:
            summary["blocked"] += 1
            audit("scheduler.dispatch_blocked", job["id"], {
                "reason": "finite_runtime_required",
            }, actor=holder_id)
            continue
        if job.get("max_cost_usd") != 0:
            summary["blocked"] += 1
            audit("scheduler.dispatch_blocked", job["id"], {
                "reason": "explicit_zero_dollar_budget_required",
            }, actor=holder_id)
            continue

        attempts = list_execution_attempts(job["id"])
        active = next((item for item in attempts if item["status"] in
                       {"prepared", "submitted", "running", "unknown"}), None)
        if active and active["status"] in {"submitted", "running"}:
            continue

        remaining_runtime = total_runtime
        checkpoint_uri = job.get("checkpoint_uri")
        previous = attempts[0] if attempts else None
        if previous and previous["status"] in {"succeeded", "failed"}:
            previous_result = previous.get("result") or {}
            previous_control = previous_result.get("control") or {}
            previous_checkpoint = previous_result.get("checkpoint") or {}
            checkpoint_status = previous_control.get("status") == "checkpointed"
            recoverable_failure = (
                previous["status"] == "failed"
                and previous_control.get("status") not in {"completed", "budget_exhausted"}
                and settings.kaggle_checkpointing_enabled
                and bool(previous_checkpoint.get("checkpoint_uri"))
            )
            if not checkpoint_status and not recoverable_failure:
                continue
            remaining_runtime = int(previous_result.get("remaining_runtime_minutes") or 0)
            checkpoint_uri = (
                previous_control.get("checkpoint_uri")
                if checkpoint_status else previous_checkpoint.get("checkpoint_uri")
            ) or previous_result.get("checkpoint_uri")
            if (previous_checkpoint.get("job_id") not in {None, job["id"]}
                    or not checkpoint_uri):
                continue
        if remaining_runtime <= 0:
            summary["blocked"] += 1
            continue

        template_id = (
            settings.kaggle_cpu_template_id if resource == ResourceKind.CPU
            else settings.kaggle_gpu_template_id if resource == ResourceKind.GPU
            else settings.kaggle_tpu_template_id
        )
        accelerator = (
            None if resource == ResourceKind.CPU
            else settings.kaggle_gpu_accelerator if resource == ResourceKind.GPU
            else settings.kaggle_tpu_accelerator
        )
        if not template_id or (resource != ResourceKind.CPU and not accelerator):
            summary["blocked"] += 1
            audit("scheduler.dispatch_blocked", job["id"], {
                "reason": "approved_template_or_accelerator_not_configured",
                "resource": resource.value,
            }, actor=holder_id)
            continue

        if resource not in quota_cache:
            try:
                quota_cache[resource] = await provider.read_quota(resource)
            except Exception:
                quota_cache[resource] = None
        quota = quota_cache[resource]
        if quota is None or quota.confidence.value != "verified" or quota.available_hours is None:
            summary["blocked"] += 1
            audit("scheduler.dispatch_blocked", job["id"], {
                "reason": "quota_unknown",
            }, actor=holder_id)
            continue

        available_minutes = int(quota.available_hours * 60)
        session_runtime = min(remaining_runtime, max_session, available_minutes)
        if session_runtime <= 0:
            summary["blocked"] += 1
            audit("scheduler.dispatch_blocked", job["id"], {
                "reason": "quota_insufficient_for_minimum_session",
                "quota_available_hours": quota.available_hours,
            }, actor=holder_id)
            continue
        if remaining_runtime > session_runtime and not settings.kaggle_checkpointing_enabled:
            summary["blocked"] += 1
            audit("scheduler.dispatch_blocked", job["id"], {
                "reason": "multi_session_workload_requires_checkpointing",
                "remaining_runtime_minutes": remaining_runtime,
                "available_session_minutes": session_runtime,
            }, actor=holder_id)
            continue

        attempt_number = active["attempt_number"] if active else len(attempts) + 1
        idempotency_key = (
            active["provider_idempotency_key"]
            if active else f"omnigrid:{job['id']}:attempt:{attempt_number}"
        )
        workload = WorkloadRequest(
            job_id=job["id"], resource=resource,
            max_runtime_minutes=session_runtime, max_cost_usd=0,
            checkpoint_uri=checkpoint_uri,
            idempotency_key=idempotency_key, template_id=template_id,
            payload=job.get("payload") or {},
            total_runtime_minutes=total_runtime,
            remaining_runtime_minutes=remaining_runtime,
        )
        try:
            provider.validate_workload(workload)
        except Exception as exc:
            summary["blocked"] += 1
            audit("scheduler.dispatch_blocked", job["id"], {
                "reason": "approved_template_preflight_failed",
                "error": str(exc)[:1000],
            }, actor=holder_id)
            continue

        attempt, _ = create_execution_attempt(job["id"], "kaggle", idempotency_key)
        dispatcher_id = f"{holder_id}:dispatch:{uuid4().hex}"
        claimed = claim_execution_attempt(attempt["id"], dispatcher_id)
        if claimed is None:
            continue
        try:
            execution = await provider.submit(workload)
            submission_result = dict(execution.metadata or {})
            submission_result.update({
                "total_runtime_minutes": total_runtime,
                "session_runtime_minutes": session_runtime,
                "remaining_runtime_minutes": max(0, remaining_runtime - session_runtime),
            })
            saved = mark_execution_attempt_submitted(
                attempt["id"], execution.execution_id,
                worker_id=dispatcher_id, result=submission_result,
            )
            summary["submitted"] += 1
            audit("scheduler.kaggle.submitted", job["id"], {
                "attempt_id": attempt["id"],
                "kernel_ref": execution.execution_id,
                "session_runtime_minutes": session_runtime,
                "remaining_runtime_minutes": max(0, remaining_runtime - session_runtime),
                "quota_remaining_hours_at_submit": quota.available_hours,
            }, actor=holder_id)
        except Exception as exc:
            try:
                finish_execution_attempt(
                    attempt["id"], "unknown", error_message=str(exc),
                    worker_id=dispatcher_id,
                )
            except ValueError:
                audit("scheduler.dispatcher_lease_lost", job["id"], {
                    "attempt_id": attempt["id"], "reason": str(exc)[:1000],
                }, actor=holder_id)
            summary["errors"] += 1
            audit("scheduler.kaggle.submission_unknown", job["id"], {
                "attempt_id": attempt["id"], "reason": str(exc)[:1000],
            }, actor=holder_id)
    return summary


def run_once(holder_id: str = WORKER_ID, batch_size: int = 20) -> dict:
    """Run one leased reconciliation and, when explicitly enabled, dispatch cycle."""
    dispatch_enabled = (
        settings.kaggle_dispatch_enabled and settings.kaggle_auto_dispatch_enabled
    )
    heartbeat_worker(holder_id, role="scheduler", details={
        "dispatch_enabled": dispatch_enabled,
    })
    if not acquire_scheduler_lease(LEASE_NAME, holder_id, ttl_seconds=120):
        return {
            "lease_acquired": False, "claimed": 0, "acknowledged": 0,
            "retried": 0, "dispatch_enabled": dispatch_enabled,
        }

    claimed_count = acknowledged = retried = 0
    dispatch_summary = {
        "enabled": dispatch_enabled, "examined": 0,
        "submitted": 0, "blocked": 0, "errors": 0,
    }
    reconcile_summary = {
        "examined": 0, "running": 0, "completed": 0,
        "continued": 0, "failed": 0, "errors": 0,
    }
    try:
        events = claim_outbox_events(holder_id, limit=batch_size, lease_seconds=60)
        claimed_count = len(events)
        for event in events:
            if not renew_scheduler_lease(LEASE_NAME, holder_id, ttl_seconds=120):
                break
            try:
                if event["event_type"] != "job.accepted":
                    raise ValueError(f"Unsupported outbox event: {event['event_type']}")
                job_id = event["payload"].get("job_id")
                job = get_job(job_id) if job_id else None
                if job is None:
                    raise ValueError("Accepted job record is missing")
                if job["state"] == "queued":
                    audit(
                        "scheduler.deferred",
                        job_id,
                        {
                            "reason": "awaiting_verified_kaggle_capacity_or_auto_dispatch",
                            "dispatch_enabled": dispatch_enabled,
                        },
                        actor=holder_id,
                    )
                if acknowledge_outbox_event(event["id"], holder_id):
                    acknowledged += 1
            except Exception as exc:
                if retry_outbox_event(event["id"], holder_id, str(exc)):
                    retried += 1

        if settings.kaggle_dispatch_enabled and renew_scheduler_lease(
            LEASE_NAME, holder_id, ttl_seconds=120
        ):
            reconcile_summary = asyncio.run(
                reconcile_active_attempts(holder_id, batch_size=batch_size)
            )
        if dispatch_enabled and renew_scheduler_lease(LEASE_NAME, holder_id, ttl_seconds=120):
            dispatch_summary = asyncio.run(
                dispatch_queued_jobs(holder_id, batch_size=batch_size)
            )
    finally:
        release_scheduler_lease(LEASE_NAME, holder_id)

    return {
        "lease_acquired": True,
        "claimed": claimed_count,
        "acknowledged": acknowledged,
        "retried": retried,
        "dispatch_enabled": dispatch_enabled,
        "reconcile": reconcile_summary,
        "dispatch": dispatch_summary,
    }


async def run_forever(interval_seconds: int = 10):
    try:
        while True:
            # run_once owns a short-lived asyncio loop for provider calls.
            # Keep it off this loop's thread to avoid nested asyncio.run().
            summary = await asyncio.to_thread(run_once)
            print(summary, flush=True)
            await asyncio.sleep(max(2, interval_seconds))
    finally:
        mark_worker_offline(WORKER_ID)


def main():
    parser = argparse.ArgumentParser(description="OMNIGRID Kaggle scheduler worker")
    parser.add_argument("--once", action="store_true", help="process one scheduler cycle and exit")
    parser.add_argument("--interval", type=int, default=10, help="poll interval in seconds")
    args = parser.parse_args()
    if args.once:
        print(run_once(), flush=True)
        mark_worker_offline(WORKER_ID)
    else:
        asyncio.run(run_forever(args.interval))


if __name__ == "__main__":
    main()
