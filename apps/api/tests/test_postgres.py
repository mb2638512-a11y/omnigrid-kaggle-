import os
from datetime import datetime, timezone
from uuid import uuid4

import pytest

from app.config import settings
from app.db import audit, create_job, get_job, init_db, queue_summary


@pytest.mark.skipif(
    not os.getenv("OMNIGRID_TEST_DATABASE_URL"),
    reason="PostgreSQL integration URL is not configured",
)
def test_postgres_persistence_and_conflict_safe_idempotency(monkeypatch):
    monkeypatch.setattr(settings, "database_url", os.environ["OMNIGRID_TEST_DATABASE_URL"])
    init_db()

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

    audit("test.postgres.integration", first["id"], {"verified": True})
    assert queue_summary()["queued"] >= 1
