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
    mark_worker_offline,
    release_scheduler_lease,
    renew_scheduler_lease,
    retry_outbox_event,
)
from .providers.base import ResourceKind, WorkloadRequest
from .providers.kaggle import KaggleKernelProvider

LEASE_NAME = "omnigrid-scheduler"
WORKER_ID = f"{os.getenv('OMNIGRID_WORKER_ID') or socket.gethostname()}-{uuid4().hex[:8]}"


async def dispatch_queued_jobs(holder_id: str, batch_size: int = 10) -> dict:
    """Submit only explicitly approved GPU/TPU jobs against verified Kaggle quota."""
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
        summary["examined"] += 1
        resource_value = job.get("resource")
        if resource_value not in {"gpu", "tpu"}:
            summary["blocked"] += 1
            audit("scheduler.dispatch_blocked", job["id"], {
                "reason": "unsupported_kaggle_resource", "resource": resource_value,
            }, actor=holder_id)
            continue
        resource = ResourceKind(resource_value)
        runtime = job.get("max_runtime_minutes")
        max_runtime = (
            settings.kaggle_max_tpu_minutes
            if resource == ResourceKind.TPU
            else settings.kaggle_max_cpu_gpu_minutes
        )
        if not isinstance(runtime, int) or runtime <= 0 or runtime > max_runtime:
            summary["blocked"] += 1
            audit("scheduler.dispatch_blocked", job["id"], {
                "reason": "runtime_missing_or_over_session_cap",
                "requested_minutes": runtime, "session_cap_minutes": max_runtime,
            }, actor=holder_id)
            continue
        if job.get("max_cost_usd") != 0:
            summary["blocked"] += 1
            audit("scheduler.dispatch_blocked", job["id"], {
                "reason": "explicit_zero_dollar_budget_required",
            }, actor=holder_id)
            continue

        template_id = (
            settings.kaggle_gpu_template_id
            if resource == ResourceKind.GPU
            else settings.kaggle_tpu_template_id
        )
        accelerator = (
            settings.kaggle_gpu_accelerator
            if resource == ResourceKind.GPU
            else settings.kaggle_tpu_accelerator
        )
        if not template_id or not accelerator:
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
        required_hours = runtime / 60
        if (quota is None or quota.confidence.value != "verified"
                or quota.available_hours is None or quota.available_hours < required_hours):
            summary["blocked"] += 1
            audit("scheduler.dispatch_blocked", job["id"], {
                "reason": "quota_unknown_or_insufficient",
                "required_hours": required_hours,
                "available_hours": quota.available_hours if quota else None,
            }, actor=holder_id)
            continue

        attempts = list_execution_attempts(job["id"])
        active = next((item for item in attempts if item["status"] in
                       {"prepared", "submitted", "running", "unknown"}), None)
        if active and active["status"] in {"submitted", "running"}:
            continue
        attempt_number = active["attempt_number"] if active else len(attempts) + 1
        idempotency_key = (
            active["provider_idempotency_key"]
            if active else f"omnigrid:{job['id']}:attempt:{attempt_number}"
        )
        workload = WorkloadRequest(
            job_id=job["id"], resource=resource,
            max_runtime_minutes=runtime, max_cost_usd=0,
            checkpoint_uri=job.get("checkpoint_uri"),
            idempotency_key=idempotency_key, template_id=template_id,
            payload=job.get("payload") or {},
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

        attempt, _ = create_execution_attempt(
            job["id"], "kaggle", idempotency_key
        )
        dispatcher_id = f"{holder_id}:dispatch:{uuid4().hex}"
        claimed = claim_execution_attempt(attempt["id"], dispatcher_id)
        if claimed is None:
            continue
        try:
            execution = await provider.submit(workload)
            saved = mark_execution_attempt_submitted(
                attempt["id"], execution.execution_id, worker_id=dispatcher_id
            )
            summary["submitted"] += 1
            audit("scheduler.kaggle.submitted", job["id"], {
                "attempt_id": attempt["id"],
                "kernel_ref": execution.execution_id,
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
