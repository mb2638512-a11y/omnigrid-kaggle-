"""Outbox consumer and conservative scheduler loop.

This worker reconciles accepted jobs and keeps them queued while no verified
provider adapter/capacity is configured. It never launches arbitrary payloads.
"""
import argparse
import asyncio
import os
import socket
from uuid import uuid4

from .db import (
    acknowledge_outbox_event,
    acquire_scheduler_lease,
    audit,
    claim_outbox_events,
    get_job,
    heartbeat_worker,
    mark_worker_offline,
    release_scheduler_lease,
    renew_scheduler_lease,
    retry_outbox_event,
)

LEASE_NAME = "omnigrid-scheduler"
WORKER_ID = f"{os.getenv('OMNIGRID_WORKER_ID') or socket.gethostname()}-{uuid4().hex[:8]}"


def run_once(holder_id: str = WORKER_ID, batch_size: int = 20) -> dict:
    """Run one leased reconciliation cycle; returns a compact operational summary."""
    heartbeat_worker(holder_id, role="scheduler", details={"dispatch_enabled": False})
    if not acquire_scheduler_lease(LEASE_NAME, holder_id, ttl_seconds=120):
        return {"lease_acquired": False, "claimed": 0, "acknowledged": 0, "retried": 0}

    claimed_count = acknowledged = retried = 0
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
                            "reason": "no_verified_provider_capacity",
                            "dispatch_enabled": False,
                        },
                        actor=holder_id,
                    )
                # Acknowledge only after the event has been reconciled. The job
                # remains queued and will be reconsidered by a future placement cycle.
                if acknowledge_outbox_event(event["id"], holder_id):
                    acknowledged += 1
            except Exception as exc:
                if retry_outbox_event(event["id"], holder_id, str(exc)):
                    retried += 1
    finally:
        release_scheduler_lease(LEASE_NAME, holder_id)

    return {
        "lease_acquired": True,
        "claimed": claimed_count,
        "acknowledged": acknowledged,
        "retried": retried,
        "dispatch_enabled": False,
    }


async def run_forever(interval_seconds: int = 10):
    try:
        while True:
            summary = run_once()
            print(summary, flush=True)
            await asyncio.sleep(max(2, interval_seconds))
    finally:
        mark_worker_offline(WORKER_ID)


def main():
    parser = argparse.ArgumentParser(description="OMNIGRID outbox scheduler worker")
    parser.add_argument("--once", action="store_true", help="process one outbox batch and exit")
    parser.add_argument("--interval", type=int, default=10, help="poll interval in seconds")
    args = parser.parse_args()
    if args.once:
        print(run_once(), flush=True)
        mark_worker_offline(WORKER_ID)
    else:
        asyncio.run(run_forever(args.interval))


if __name__ == "__main__":
    main()
