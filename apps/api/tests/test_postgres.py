import os
from datetime import datetime, timezone
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config

from app.config import settings
from app.db import (audit, create_job, get_job, queue_summary, connect, outbox_events, select, create_execution_attempt, list_execution_attempts)


@pytest.mark.skipif(
    not os.getenv("OMNIGRID_TEST_DATABASE_URL"),
    reason="PostgreSQL integration URL is not configured",
)
def test_postgres_migrations_persistence_outbox_and_idempotency(monkeypatch):
    database_url = os.environ["OMNIGRID_TEST_DATABASE_URL"]
    monkeypatch.setattr(settings, "database_url", database_url)

    migration_config = Config("alembic.ini")
    migration_config.set_main_option("sqlalchemy.url", database_url.replace("%", "%%"))
    command.upgrade(migration_config, "head")

    key = f"postgres-integration-{uuid4()}"
    now = datetime.now(timezone.utc).isoformat()
    request = {
        "id": str(uuid4()),
        "idempotency_key": key,
        "name": "postgres-integration",
        "resource": "cpu",
        "payload": {"artifact_uri": "s3://integration-test/artifact"},
        "max_runtime_minutes": 5,
        "max_cost_usd": 0,
        "checkpoint_uri": None,
        "created_at": now,
    }

    first, created = create_job(request)
    duplicate_request = {**request, "id": str(uuid4())}
    second, duplicate_created = create_job(duplicate_request)

    assert created is True
    assert duplicate_created is False
    assert first["id"] == second["id"]
    assert get_job(first["id"])["payload"] == request["payload"]

    with connect() as conn:
        events = conn.execute(
            select(outbox_events).where(outbox_events.c.aggregate_id == first["id"])
        ).mappings().all()
    assert len(events) == 1
    assert events[0]["event_type"] == "job.accepted"

    attempt, attempt_created = create_execution_attempt(
        first["id"], "test-provider", f"postgres-attempt-{uuid4()}", worker_id="ci-worker"
    )
    assert attempt_created is True
    assert attempt["status"] == "prepared"
    assert len(list_execution_attempts(first["id"])) == 1

    audit("test.postgres.integration", first["id"], {"verified": True})
    assert queue_summary()["queued"] >= 1
