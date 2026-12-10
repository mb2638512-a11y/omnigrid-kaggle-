from app.db import (
    acknowledge_outbox_event,
    acquire_scheduler_lease,
    claim_outbox_events,
    connect,
    create_job,
    init_db,
    outbox_events,
    release_scheduler_lease,
    renew_scheduler_lease,
    retry_outbox_event,
    scheduler_leases,
    select,
)
from app.config import settings


def _fresh_db(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "database_url", None)
    monkeypatch.setattr(settings, "database_path", str(tmp_path / "scheduler.sqlite3"))
    init_db()


def _make_job(key):
    from uuid import uuid4
    from datetime import datetime, timezone
    return {
        "id": str(uuid4()), "idempotency_key": key, "name": "outbox-test",
        "resource": "cpu", "payload": {"test": True},
        "created_at": datetime.now(timezone.utc).isoformat(),
    }


def test_outbox_claim_ack_and_retry_are_owner_scoped(tmp_path, monkeypatch):
    _fresh_db(tmp_path, monkeypatch)
    job, created = create_job(_make_job("outbox-claim-key-01"))
    assert created is True

    claimed = claim_outbox_events("worker-a", limit=10, lease_seconds=60)
    assert len(claimed) == 1
    event = claimed[0]
    assert event["aggregate_id"] == job["id"]
    assert event["payload"]["job_id"] == job["id"]
    assert event["attempts"] == 1

    # A second worker cannot claim an event while its claim is live.
    assert claim_outbox_events("worker-b", limit=10, lease_seconds=60) == []
    assert acknowledge_outbox_event(event["id"], "wrong-worker") is False
    assert retry_outbox_event(event["id"], "worker-a", "temporary downstream error") is True

    reclaimed = claim_outbox_events("worker-b", limit=10, lease_seconds=60)
    assert len(reclaimed) == 1
    assert reclaimed[0]["attempts"] == 2
    assert acknowledge_outbox_event(reclaimed[0]["id"], "worker-b") is True
    assert claim_outbox_events("worker-c", limit=10, lease_seconds=60) == []


def test_scheduler_lease_is_exclusive_and_owner_scoped(tmp_path, monkeypatch):
    _fresh_db(tmp_path, monkeypatch)
    assert acquire_scheduler_lease("dispatch", "instance-a", ttl_seconds=60) is True
    assert acquire_scheduler_lease("dispatch", "instance-b", ttl_seconds=60) is False
    # The current holder may renew its own lease.
    assert acquire_scheduler_lease("dispatch", "instance-a", ttl_seconds=90) is True
    assert renew_scheduler_lease("dispatch", "instance-b") is False
    assert renew_scheduler_lease("dispatch", "instance-a", ttl_seconds=120) is True
    assert release_scheduler_lease("dispatch", "instance-b") is False
    assert release_scheduler_lease("dispatch", "instance-a") is True
    assert acquire_scheduler_lease("dispatch", "instance-b", ttl_seconds=60) is True


def test_outbox_claim_is_bounded(tmp_path, monkeypatch):
    _fresh_db(tmp_path, monkeypatch)
    for i in range(3):
        create_job(_make_job(f"bounded-outbox-key-{i:02d}"))
    claimed = claim_outbox_events("worker-a", limit=2)
    assert len(claimed) == 2
