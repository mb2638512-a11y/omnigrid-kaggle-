import json
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock

from sqlalchemy import (
    Column, Float, Integer, MetaData, String, Table, Text, UniqueConstraint,
    create_engine, select, update, func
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
    """Persist job and outbox notification atomically; idempotency survives concurrent retries."""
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
            ))
        else:
            from sqlalchemy.dialects.sqlite import insert
            result = conn.execute(insert(jobs).values(**values).on_conflict_do_nothing(
                index_elements=[jobs.c.idempotency_key]
            ))
        created = result.rowcount == 1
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
    timestamp = now_iso()
    with connect() as conn:
        result = conn.execute(
            update(jobs).where(jobs.c.id == job_id, jobs.c.state == "queued").values(
                state="cancelled", status_message="Cancelled before dispatch.",
                updated_at=timestamp,
            )
        )
        row = conn.execute(select(jobs).where(jobs.c.id == job_id)).mappings().first()
    return serialize_job(row), result.rowcount == 1
