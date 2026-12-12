import json
from contextlib import contextmanager
from datetime import datetime, timezone, timedelta
from pathlib import Path
from threading import Lock

from sqlalchemy import (
    CheckConstraint, Column, Float, ForeignKey, Index, Integer, MetaData, String, Table, Text, UniqueConstraint,
    create_engine, select, update, func, or_, and_
)
from sqlalchemy.engine import Engine

from .config import settings

metadata = MetaData()
audit_events = Table(
    "audit_events", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("event_type", String(120), nullable=False),
    Column("actor", String(160), nullable=False, server_default="system"),
    Column("resource", String(255)),
    Column("details_json", Text, nullable=False, server_default="{}"),
    Column("created_at", String(40), nullable=False),
)
jobs = Table(
    "jobs", metadata,
    Column("id", String(36), primary_key=True),
    Column("idempotency_key", String(128), nullable=False),
    Column("name", String(100), nullable=False),
    Column("resource", String(8), nullable=False),
    Column("payload_json", Text, nullable=False),
    Column("max_runtime_minutes", Integer),
    Column("max_cost_usd", Float),
    Column("checkpoint_uri", String(2048)),
    Column("state", String(16), nullable=False),
    Column("status_message", Text, nullable=False),
    Column("created_at", String(40), nullable=False),
    Column("updated_at", String(40), nullable=False),
    UniqueConstraint("idempotency_key", name="uq_jobs_idempotency_key"),
)
outbox_events = Table(
    "outbox_events", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("event_type", String(120), nullable=False),
    Column("aggregate_id", String(36), nullable=False),
    Column("payload_json", Text, nullable=False),
    Column("created_at", String(40), nullable=False),
    Column("published_at", String(40)),
    Column("locked_by", String(160)),
    Column("locked_until", String(40)),
    Column("attempts", Integer, nullable=False, server_default="0"),
    Column("last_error", Text),
)
provider_connections = Table(
    "provider_connections", metadata,
    Column("id", String(36), primary_key=True),
    Column("provider_id", String(80), nullable=False),
    Column("account_label", String(120), nullable=False),
    Column("credentials_ciphertext", Text, nullable=False),
    Column("status", String(20), nullable=False, server_default="pending"),
    Column("created_at", String(40), nullable=False),
    Column("updated_at", String(40), nullable=False),
    Column("last_tested_at", String(40)),
    Column("last_error", Text),
    Column("capabilities_json", Text),
    Column("quota_json", Text),
    CheckConstraint("status IN ('pending','connected','error')", name="ck_provider_connection_status"),
)
Index("idx_provider_connections_provider_created", provider_connections.c.provider_id, provider_connections.c.created_at)
scheduler_leases = Table(
    "scheduler_leases", metadata,
    Column("lease_name", String(120), primary_key=True),
    Column("holder_id", String(160), nullable=False),
    Column("expires_at", String(40), nullable=False),
    Column("updated_at", String(40), nullable=False),
)

_engines: dict[str, Engine] = {}
_engine_lock = Lock()


def now_iso():
    return datetime.now(timezone.utc).isoformat()


def _database_url() -> str:
    if settings.database_url:
        return settings.database_url
    path = Path(settings.database_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    return f"sqlite:///{path.resolve()}"


def get_engine() -> Engine:
    url = _database_url()
    with _engine_lock:
        if url not in _engines:
            options = {"pool_pre_ping": True}
            if url.startswith("sqlite:"):
                options["connect_args"] = {"check_same_thread": False, "timeout": 15}
            _engines[url] = create_engine(url, **options)
        return _engines[url]


@contextmanager
def connect():
    with get_engine().begin() as conn:
        if conn.dialect.name == "sqlite":
            conn.exec_driver_sql("PRAGMA foreign_keys=ON")
        yield conn


def init_db():
    metadata.create_all(get_engine())


def audit(event_type, resource=None, details=None, actor="system"):
    with connect() as conn:
        conn.execute(audit_events.insert().values(
            event_type=event_type, actor=actor, resource=resource,
            details_json=json.dumps(details or {}, separators=(",", ":")),
            created_at=now_iso(),
        ))


def recent_events(limit=50):
    with connect() as conn:
        rows = conn.execute(
            select(audit_events).order_by(audit_events.c.id.desc()).limit(max(1, min(limit, 200)))
        ).mappings().all()
    return [{**dict(row), "details": json.loads(row["details_json"])} for row in rows]


def serialize_job(row):
    if row is None:
        return None
    result = dict(row)
    result["payload"] = json.loads(result.pop("payload_json"))
    return result


def create_job(job):
    """Persist job and its outbox event atomically; duplicate intake returns the original job."""
    values = {
        "id": job["id"], "idempotency_key": job["idempotency_key"],
        "name": job["name"], "resource": job["resource"],
        "payload_json": json.dumps(job["payload"], separators=(",", ":")),
        "max_runtime_minutes": job.get("max_runtime_minutes"),
        "max_cost_usd": job.get("max_cost_usd"),
        "checkpoint_uri": job.get("checkpoint_uri"), "state": "queued",
        "status_message": "Persisted in queue; no provider has been assigned yet.",
        "created_at": job["created_at"], "updated_at": job["created_at"],
    }
    with connect() as conn:
        if conn.dialect.name == "postgresql":
            from sqlalchemy.dialects.postgresql import insert
            result = conn.execute(insert(jobs).values(**values).on_conflict_do_nothing(
                index_elements=[jobs.c.idempotency_key]
            ).returning(jobs.c.id))
        else:
            from sqlalchemy.dialects.sqlite import insert
            result = conn.execute(insert(jobs).values(**values).on_conflict_do_nothing(
                index_elements=[jobs.c.idempotency_key]
            ).returning(jobs.c.id))
        created = result.scalar_one_or_none() is not None
        if created:
            conn.execute(outbox_events.insert().values(
                event_type="job.accepted", aggregate_id=job["id"],
                payload_json=json.dumps({"job_id": job["id"], "resource": job["resource"]},
                                        separators=(",", ":")),
                created_at=job["created_at"],
            ))
        row = conn.execute(
            select(jobs).where(jobs.c.idempotency_key == job["idempotency_key"])
        ).mappings().one()
    return serialize_job(row), created


def get_job(job_id):
    with connect() as conn:
        row = conn.execute(select(jobs).where(jobs.c.id == job_id)).mappings().first()
    return serialize_job(row)


def list_jobs(limit=50):
    with connect() as conn:
        rows = conn.execute(
            select(jobs).order_by(jobs.c.created_at.desc()).limit(max(1, min(limit, 200)))
        ).mappings().all()
    return [serialize_job(row) for row in rows]


def queue_summary():
    with connect() as conn:
        rows = conn.execute(
            select(jobs.c.state, func.count().label("count")).group_by(jobs.c.state)
        ).all()
    counts = {row.state: row.count for row in rows}
    return {"counts": counts, "queued": counts.get("queued", 0),
            "running": counts.get("running", 0), "completed": counts.get("completed", 0),
            "failed": counts.get("failed", 0)}


def cancel_queued_job(job_id):
    """Cancel only jobs that have not entered a prepared or active provider attempt."""
    timestamp = now_iso()
    active_attempt = select(execution_attempts.c.id).where(
        execution_attempts.c.job_id == job_id,
        execution_attempts.c.status.in_(("prepared", "unknown", "submitted", "running")),
    ).exists()
    with connect() as conn:
        result = conn.execute(
            update(jobs).where(
                jobs.c.id == job_id,
                jobs.c.state == "queued",
                ~active_attempt,
            ).values(
                state="cancelled", status_message="Cancelled before dispatch.",
                updated_at=timestamp,
            )
        )
        row = conn.execute(select(jobs).where(jobs.c.id == job_id)).mappings().first()
    return serialize_job(row), result.rowcount == 1


def acquire_scheduler_lease(lease_name: str, holder_id: str, ttl_seconds: int = 30) -> bool:
    """Atomically acquire or renew a named lease; expired holders can be replaced."""
    now = datetime.now(timezone.utc)
    now_text = now.isoformat()
    expires = (now + timedelta(seconds=max(1, min(ttl_seconds, 3600)))).isoformat()
    values = {"lease_name": lease_name, "holder_id": holder_id,
              "expires_at": expires, "updated_at": now_text}
    with connect() as conn:
        if conn.dialect.name == "postgresql":
            from sqlalchemy.dialects.postgresql import insert
        else:
            from sqlalchemy.dialects.sqlite import insert
        statement = insert(scheduler_leases).values(**values)
        statement = statement.on_conflict_do_update(
            index_elements=[scheduler_leases.c.lease_name],
            set_={"holder_id": holder_id, "expires_at": expires, "updated_at": now_text},
            where=or_(scheduler_leases.c.expires_at <= now_text,
                      scheduler_leases.c.holder_id == holder_id),
        ).returning(scheduler_leases.c.lease_name)
        return conn.execute(statement).first() is not None



def renew_scheduler_lease(lease_name: str, holder_id: str, ttl_seconds: int = 120) -> bool:
    """Renew only a live lease owned by this worker; expired leases must be reacquired."""
    now = datetime.now(timezone.utc)
    now_text = now.isoformat()
    expires = (now + timedelta(seconds=max(1, min(ttl_seconds, 3600)))).isoformat()
    with connect() as conn:
        result = conn.execute(
            update(scheduler_leases).where(
                scheduler_leases.c.lease_name == lease_name,
                scheduler_leases.c.holder_id == holder_id,
                scheduler_leases.c.expires_at > now_text,
            ).values(expires_at=expires, updated_at=now_text)
        )
    return result.rowcount == 1


def release_scheduler_lease(lease_name: str, holder_id: str) -> bool:
    with connect() as conn:
        result = conn.execute(
            scheduler_leases.delete().where(
                scheduler_leases.c.lease_name == lease_name,
                scheduler_leases.c.holder_id == holder_id,
            )
        )
    return result.rowcount == 1


def claim_outbox_events(holder_id: str, limit: int = 20, lease_seconds: int = 60):
    """Claim pending events with row locks on PostgreSQL and conditional updates on SQLite."""
    now = datetime.now(timezone.utc)
    now_text = now.isoformat()
    locked_until = (now + timedelta(seconds=max(1, min(lease_seconds, 3600)))).isoformat()
    claimed = []
    with connect() as conn:
        query = select(outbox_events).where(
            outbox_events.c.published_at.is_(None),
            or_(outbox_events.c.locked_until.is_(None),
                outbox_events.c.locked_until <= now_text),
        ).order_by(outbox_events.c.id).limit(max(1, min(limit, 100)))
        if conn.dialect.name == "postgresql":
            query = query.with_for_update(skip_locked=True)
        candidates = conn.execute(query).mappings().all()
        for candidate in candidates:
            result = conn.execute(
                update(outbox_events).where(
                    outbox_events.c.id == candidate["id"],
                    outbox_events.c.published_at.is_(None),
                    or_(outbox_events.c.locked_until.is_(None),
                        outbox_events.c.locked_until <= now_text),
                ).values(
                    locked_by=holder_id, locked_until=locked_until,
                    attempts=outbox_events.c.attempts + 1,
                ).returning(outbox_events)
            ).mappings().first()
            if result:
                claimed.append(dict(result))
    for event in claimed:
        event["payload"] = json.loads(event.pop("payload_json"))
    return claimed


def acknowledge_outbox_event(event_id: int, holder_id: str) -> bool:
    with connect() as conn:
        result = conn.execute(
            update(outbox_events).where(
                outbox_events.c.id == event_id,
                outbox_events.c.locked_by == holder_id,
                outbox_events.c.published_at.is_(None),
            ).values(published_at=now_iso(), locked_by=None, locked_until=None, last_error=None)
        )
    return result.rowcount == 1


def retry_outbox_event(event_id: int, holder_id: str, error: str) -> bool:
    with connect() as conn:
        result = conn.execute(
            update(outbox_events).where(
                outbox_events.c.id == event_id,
                outbox_events.c.locked_by == holder_id,
                outbox_events.c.published_at.is_(None),
            ).values(
                locked_by=None, locked_until=None, last_error=error[:2000]
            )
        )
    return result.rowcount == 1

worker_instances = Table(
    "worker_instances", metadata,
    Column("worker_id", String(160), primary_key=True),
    Column("role", String(80), nullable=False),
    Column("status", String(24), nullable=False, server_default="online"),
    Column("started_at", String(40), nullable=False),
    Column("last_heartbeat_at", String(40), nullable=False),
    Column("metadata_json", Text, nullable=False, server_default="{}"),
)


def heartbeat_worker(worker_id: str, role: str = "scheduler", details: dict | None = None):
    """Create or refresh a worker registration without resetting its first-seen time."""
    timestamp = now_iso()
    values = {
        "worker_id": worker_id,
        "role": role,
        "status": "online",
        "started_at": timestamp,
        "last_heartbeat_at": timestamp,
        "metadata_json": json.dumps(details or {}, separators=(",", ":")),
    }
    with connect() as conn:
        if conn.dialect.name == "postgresql":
            from sqlalchemy.dialects.postgresql import insert
        else:
            from sqlalchemy.dialects.sqlite import insert
        statement = insert(worker_instances).values(**values)
        statement = statement.on_conflict_do_update(
            index_elements=[worker_instances.c.worker_id],
            set_={
                "role": role,
                "status": "online",
                "last_heartbeat_at": timestamp,
                "metadata_json": values["metadata_json"],
            },
        )
        conn.execute(statement)


def mark_worker_offline(worker_id: str):
    with connect() as conn:
        result = conn.execute(
            update(worker_instances)
            .where(worker_instances.c.worker_id == worker_id)
            .values(status="offline", last_heartbeat_at=now_iso())
        )
    return result.rowcount == 1


def list_workers(stale_after_seconds: int = 30):
    cutoff = (datetime.now(timezone.utc) - timedelta(
        seconds=max(5, min(stale_after_seconds, 3600))
    )).isoformat()
    with connect() as conn:
        rows = conn.execute(
            select(worker_instances).order_by(worker_instances.c.worker_id)
        ).mappings().all()
    result = []
    for row in rows:
        item = dict(row)
        item["metadata"] = json.loads(item.pop("metadata_json"))
        if item["status"] == "online" and item["last_heartbeat_at"] < cutoff:
            item["health"] = "stale"
        else:
            item["health"] = item["status"]
        result.append(item)
    return result

execution_attempts = Table(
    "execution_attempts", metadata,
    Column("id", String(36), primary_key=True),
    Column("job_id", Text, ForeignKey("jobs.id", ondelete="CASCADE"), nullable=False),
    Column("attempt_number", Integer, nullable=False),
    Column("provider", String(80), nullable=False),
    Column("provider_idempotency_key", String(160), nullable=False),
    Column("status", String(24), nullable=False, server_default="prepared"),
    Column("worker_id", String(160)),
    Column("provider_execution_id", String(255)),
    Column("lease_expires_at", String(40)),
    Column("error_message", Text),
    Column("result_json", Text),
    Column("created_at", String(40), nullable=False),
    Column("updated_at", String(40), nullable=False),
    UniqueConstraint("job_id", "attempt_number", name="uq_attempt_job_number"),
    UniqueConstraint("provider", "provider_idempotency_key",
                     name="uq_attempt_provider_idempotency"),
)


def serialize_attempt(row):
    if row is None:
        return None
    item = dict(row)
    raw_result = item.pop("result_json", None)
    item["result"] = json.loads(raw_result) if raw_result else None
    return item


def create_execution_attempt(job_id: str, provider: str, provider_idempotency_key: str,
                             worker_id: str | None = None, lease_seconds: int = 120):
    """Prepare a durable attempt; provider submission remains a separate explicit step."""
    from uuid import uuid4
    timestamp = now_iso()
    with connect() as conn:
        job = conn.execute(
            select(jobs).where(jobs.c.id == job_id).with_for_update()
        ).mappings().first()
        if job is None:
            raise ValueError("Job does not exist")
        existing = conn.execute(
            select(execution_attempts).where(
                execution_attempts.c.provider == provider,
                execution_attempts.c.provider_idempotency_key == provider_idempotency_key,
            )
        ).mappings().first()
        if existing is not None:
            if existing["job_id"] != job_id:
                raise ValueError("Provider idempotency key is already bound to another job")
            return serialize_attempt(existing), False
        active = conn.execute(
            select(execution_attempts).where(
                execution_attempts.c.job_id == job_id,
                execution_attempts.c.status.in_(("prepared", "submitted", "running", "unknown")),
            ).order_by(execution_attempts.c.attempt_number.desc())
        ).mappings().first()
        if active is not None:
            return serialize_attempt(active), False
        if job["state"] not in {"queued", "failed"}:
            raise ValueError("Job is not eligible for a new execution attempt")
        last_number = conn.execute(
            select(func.max(execution_attempts.c.attempt_number)).where(
                execution_attempts.c.job_id == job_id
            )
        ).scalar_one()
        values = {
            "id": str(uuid4()), "job_id": job_id,
            "attempt_number": (last_number or 0) + 1,
            "provider": provider, "provider_idempotency_key": provider_idempotency_key,
            "status": "prepared", "worker_id": worker_id,
            "lease_expires_at": None, "created_at": timestamp,
            "updated_at": timestamp,
        }
        conn.execute(execution_attempts.insert().values(**values))
        return values, True



def claim_execution_attempt(attempt_id: str, worker_id: str, lease_seconds: int = 120):
    """Atomically fence one dispatcher while it prepares or reconciles a provider submission."""
    now = datetime.now(timezone.utc)
    now_text = now.isoformat()
    lease_until = (now + timedelta(
        seconds=max(5, min(lease_seconds, 3600))
    )).isoformat()
    with connect() as conn:
        result = conn.execute(
            update(execution_attempts).where(
                execution_attempts.c.id == attempt_id,
                execution_attempts.c.status.in_(("prepared", "unknown")),
                or_(
                    execution_attempts.c.lease_expires_at.is_(None),
                    execution_attempts.c.lease_expires_at <= now_text,
                    execution_attempts.c.worker_id == worker_id,
                ),
            ).values(
                worker_id=worker_id,
                lease_expires_at=lease_until,
                updated_at=now_text,
            ).returning(execution_attempts)
        ).mappings().first()
    return serialize_attempt(result) if result else None


def mark_execution_attempt_submitted(attempt_id: str, provider_execution_id: str, worker_id: str | None = None, result: dict | None = None):
    """Record provider acceptance and move the job to running atomically."""
    timestamp = now_iso()
    with connect() as conn:
        attempt = conn.execute(
            select(execution_attempts).where(
                execution_attempts.c.id == attempt_id
            ).with_for_update()
        ).mappings().first()
        if attempt is None:
            return None
        if worker_id is not None and (
            attempt["worker_id"] != worker_id
            or not attempt["lease_expires_at"]
            or attempt["lease_expires_at"] <= timestamp
        ):
            raise ValueError("Dispatcher lease was lost before provider acceptance was recorded")
        if attempt["status"] in {"submitted", "running"}:
            if attempt["provider_execution_id"] != provider_execution_id:
                raise ValueError("Attempt already references a different provider execution")
            return serialize_attempt(attempt)
        if attempt["status"] not in {"prepared", "unknown"}:
            raise ValueError("Only a prepared or unknown attempt can be reconciled")
        attempt_values = {
            "status": "submitted",
            "provider_execution_id": provider_execution_id,
            "updated_at": timestamp,
            "lease_expires_at": None,
        }
        if result is not None:
            attempt_values["result_json"] = json.dumps(result, separators=(",", ":"))
        conn.execute(
            update(execution_attempts).where(
                execution_attempts.c.id == attempt_id,
                execution_attempts.c.status.in_(("prepared", "unknown")),
            ).values(**attempt_values)
        )
        conn.execute(
            update(jobs).where(jobs.c.id == attempt["job_id"]).values(
                state="running", status_message="Provider accepted execution.",
                updated_at=timestamp,
            )
        )
        return serialize_attempt(conn.execute(
            select(execution_attempts).where(execution_attempts.c.id == attempt_id)
        ).mappings().one())


def mark_execution_attempt_running(attempt_id: str):
    timestamp = now_iso()
    with connect() as conn:
        attempt = conn.execute(
            select(execution_attempts).where(
                execution_attempts.c.id == attempt_id
            ).with_for_update()
        ).mappings().first()
        if attempt is None:
            return None
        if attempt["status"] in {"succeeded", "failed", "cancelled"}:
            return serialize_attempt(attempt)
        conn.execute(
            update(execution_attempts).where(
                execution_attempts.c.id == attempt_id,
                execution_attempts.c.status.in_(("submitted", "running")),
            ).values(status="running", updated_at=timestamp)
        )
        conn.execute(
            update(jobs).where(jobs.c.id == attempt["job_id"]).values(
                state="running", status_message="Provider reports execution running.",
                updated_at=timestamp,
            )
        )
        return serialize_attempt(conn.execute(
            select(execution_attempts).where(execution_attempts.c.id == attempt_id)
        ).mappings().one())


def finish_execution_attempt(attempt_id: str, status: str, error_message: str | None = None,
                             result: dict | None = None, worker_id: str | None = None,
                             job_state_override: str | None = None):
    """Persist a terminal provider result and synchronize the parent job state."""
    if status not in {"succeeded", "failed", "cancelled", "unknown"}:
        raise ValueError("Unsupported terminal attempt status")
    if job_state_override is not None and not (
        status in {"succeeded", "failed"} and job_state_override == "queued"
    ):
        raise ValueError("Only checkpointed attempts may requeue a job")
    timestamp = now_iso()
    with connect() as conn:
        attempt = conn.execute(
            select(execution_attempts).where(
                execution_attempts.c.id == attempt_id
            ).with_for_update()
        ).mappings().first()
        if attempt is None:
            return None
        if worker_id is not None and (
            attempt["worker_id"] != worker_id
            or not attempt["lease_expires_at"]
            or attempt["lease_expires_at"] <= timestamp
        ):
            raise ValueError("Dispatcher lease was lost before submission outcome was recorded")
        if attempt["status"] in {"succeeded", "failed", "cancelled"}:
            if attempt["status"] != status:
                raise ValueError("A terminal execution attempt cannot change outcome")
            if status in {"succeeded", "failed"} and result is not None:
                conn.execute(
                    update(execution_attempts).where(
                        execution_attempts.c.id == attempt_id
                    ).values(
                        result_json=json.dumps(result, separators=(",", ":")),
                        updated_at=timestamp,
                    )
                )
                if job_state_override == "queued":
                    message = (
                        "Checkpoint saved after a failed session; queued for recovery."
                        if status == "failed"
                        else "Checkpoint saved; queued for the next Kaggle session."
                    )
                    conn.execute(
                        update(jobs).where(jobs.c.id == attempt["job_id"]).values(
                            state="queued",
                            status_message=message,
                            updated_at=timestamp,
                        )
                    )
                return serialize_attempt(conn.execute(
                    select(execution_attempts).where(
                        execution_attempts.c.id == attempt_id
                    )
                ).mappings().one())
            return serialize_attempt(attempt)
        conn.execute(
            update(execution_attempts).where(execution_attempts.c.id == attempt_id).values(
                status=status, error_message=(error_message or "")[:4000] or None,
                result_json=json.dumps(result, separators=(",", ":")) if result is not None else None,
                updated_at=timestamp, lease_expires_at=None,
            )
        )
        if status in {"succeeded", "failed", "cancelled"}:
            job_state = job_state_override or {
                "succeeded": "completed", "failed": "failed",
                "cancelled": "cancelled",
            }[status]
            message = (
                "Checkpoint saved after a failed session; queued for recovery."
                if job_state == "queued" and status == "failed"
                else "Checkpoint saved; queued for the next Kaggle session."
                if job_state == "queued"
                else f"Execution {status}."
            )
            conn.execute(
                update(jobs).where(jobs.c.id == attempt["job_id"]).values(
                    state=job_state,
                    status_message=message,
                    updated_at=timestamp,
                )
            )
        return serialize_attempt(conn.execute(
            select(execution_attempts).where(execution_attempts.c.id == attempt_id)
        ).mappings().one())


def list_execution_attempts(job_id: str):
    with connect() as conn:
        rows = conn.execute(
            select(execution_attempts).where(
                execution_attempts.c.job_id == job_id
            ).order_by(execution_attempts.c.attempt_number.desc())
        ).mappings().all()
    items = []
    for row in rows:
        items.append(serialize_attempt(row))
    return items


def serialize_provider_connection(row):
    if row is None:
        return None
    result = dict(row)
    result.pop("credentials_ciphertext", None)
    result["capabilities"] = json.loads(result.pop("capabilities_json") or "null")
    result["quotas"] = json.loads(result.pop("quota_json") or "null")
    return result


def create_provider_connection(connection):
    values = {
        "id": connection["id"],
        "provider_id": connection["provider_id"],
        "account_label": connection["account_label"],
        "credentials_ciphertext": connection["credentials_ciphertext"],
        "status": "pending",
        "created_at": connection["created_at"],
        "updated_at": connection["created_at"],
    }
    with connect() as conn:
        conn.execute(provider_connections.insert().values(**values))
        row = conn.execute(
            select(provider_connections).where(provider_connections.c.id == connection["id"])
        ).mappings().one()
    return serialize_provider_connection(row)


def get_provider_connection(connection_id: str):
    with connect() as conn:
        row = conn.execute(
            select(provider_connections).where(provider_connections.c.id == connection_id)
        ).mappings().first()
    return dict(row) if row else None


def list_provider_connections(provider_id: str | None = None):
    query = select(provider_connections).order_by(provider_connections.c.created_at.desc())
    if provider_id:
        query = query.where(provider_connections.c.provider_id == provider_id)
    with connect() as conn:
        rows = conn.execute(query).mappings().all()
    return [serialize_provider_connection(row) for row in rows]


def update_provider_connection_test(connection_id: str, status: str,
                                    capabilities: dict | None = None,
                                    quotas: list | None = None,
                                    error: str | None = None):
    timestamp = now_iso()
    with connect() as conn:
        result = conn.execute(
            update(provider_connections).where(provider_connections.c.id == connection_id).values(
                status=status, updated_at=timestamp, last_tested_at=timestamp,
                last_error=error,
                capabilities_json=json.dumps(capabilities, separators=(",", ":")) if capabilities is not None else None,
                quota_json=json.dumps(quotas, separators=(",", ":")) if quotas is not None else None,
            )
        )
        row = conn.execute(
            select(provider_connections).where(provider_connections.c.id == connection_id)
        ).mappings().first()
    return serialize_provider_connection(row) if result.rowcount == 1 else None


def delete_provider_connection(connection_id: str):
    with connect() as conn:
        result = conn.execute(
            provider_connections.delete().where(provider_connections.c.id == connection_id)
        )
    return result.rowcount == 1
