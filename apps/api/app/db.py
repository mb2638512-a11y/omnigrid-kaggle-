import json
from contextlib import contextmanager
from pathlib import Path
from datetime import datetime, timezone

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine

from .config import settings


def now_iso():
    return datetime.now(timezone.utc).isoformat()


def _database_url() -> str:
    if settings.database_url:
        return settings.database_url
    path = Path(settings.database_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    return f"sqlite:///{path.resolve()}"


def _engine() -> Engine:
    url = _database_url()
    options = {"pool_pre_ping": True}
    if url.startswith("sqlite:"):
        options["connect_args"] = {"check_same_thread": False, "timeout": 15}
    return create_engine(url, **options)


@contextmanager
def connect():
    engine = _engine()
    try:
        with engine.begin() as conn:
            if engine.dialect.name == "sqlite":
                conn.execute(text("PRAGMA foreign_keys=ON"))
            yield conn
    finally:
        engine.dispose()


def init_db():
    with connect() as conn:
        if conn.dialect.name == "postgresql":
            audit_id = "BIGSERIAL PRIMARY KEY"
        else:
            audit_id = "INTEGER PRIMARY KEY AUTOINCREMENT"
        conn.execute(text(f"""CREATE TABLE IF NOT EXISTS audit_events (
            id {audit_id}, event_type TEXT NOT NULL,
            actor TEXT NOT NULL DEFAULT 'system', resource TEXT,
            details_json TEXT NOT NULL DEFAULT '{{}}', created_at TEXT NOT NULL)"""))
        conn.execute(text("CREATE INDEX IF NOT EXISTS idx_audit_created ON audit_events(created_at)"))
        conn.execute(text("""CREATE TABLE IF NOT EXISTS jobs (
            id TEXT PRIMARY KEY,
            idempotency_key TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            resource TEXT NOT NULL CHECK(resource IN ('cpu','gpu','tpu')),
            payload_json TEXT NOT NULL,
            max_runtime_minutes INTEGER,
            max_cost_usd REAL,
            checkpoint_uri TEXT,
            state TEXT NOT NULL CHECK(state IN ('queued','paused','running','completed','failed','cancelled')),
            status_message TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL)"""))
        conn.execute(text("CREATE INDEX IF NOT EXISTS idx_jobs_state_created ON jobs(state,created_at)"))


def audit(event_type, resource=None, details=None):
    with connect() as conn:
        conn.execute(text("""INSERT INTO audit_events
            (event_type,resource,details_json,created_at) VALUES
            (:event_type,:resource,:details_json,:created_at)"""),
            {"event_type": event_type, "resource": resource,
             "details_json": json.dumps(details or {}, separators=(",", ":")),
             "created_at": now_iso()})


def recent_events(limit=50):
    with connect() as conn:
        rows = conn.execute(text(
            "SELECT * FROM audit_events ORDER BY id DESC LIMIT :limit"),
            {"limit": max(1, min(limit, 200))}).mappings().all()
    return [{**dict(row), "details": json.loads(row["details_json"])} for row in rows]


def create_job(job):
    """Atomically persist a job; concurrent retries share the unique idempotency key."""
    values = {
        "id": job["id"], "idempotency_key": job["idempotency_key"],
        "name": job["name"], "resource": job["resource"],
        "payload_json": json.dumps(job["payload"], separators=(",", ":")),
        "max_runtime_minutes": job.get("max_runtime_minutes"),
        "max_cost_usd": job.get("max_cost_usd"),
        "checkpoint_uri": job.get("checkpoint_uri"), "state": "queued",
        "status_message": "Persisted in queue; no provider has been assigned yet.",
        "created_at": job["created_at"], "updated_at": job["created_at"]}
    with connect() as conn:
        result = conn.execute(text("""INSERT INTO jobs
            (id,idempotency_key,name,resource,payload_json,max_runtime_minutes,max_cost_usd,
             checkpoint_uri,state,status_message,created_at,updated_at)
            VALUES (:id,:idempotency_key,:name,:resource,:payload_json,:max_runtime_minutes,
             :max_cost_usd,:checkpoint_uri,:state,:status_message,:created_at,:updated_at)
            ON CONFLICT (idempotency_key) DO NOTHING"""), values)
        row = conn.execute(text("SELECT * FROM jobs WHERE idempotency_key=:key"),
                           {"key": job["idempotency_key"]}).mappings().one()
        created = result.rowcount == 1
    return serialize_job(row), created


def serialize_job(row):
    if row is None:
        return None
    result = dict(row)
    result["payload"] = json.loads(result.pop("payload_json"))
    return result


def get_job(job_id):
    with connect() as conn:
        row = conn.execute(text("SELECT * FROM jobs WHERE id=:id"),
                           {"id": job_id}).mappings().first()
    return serialize_job(row)


def list_jobs(limit=50):
    with connect() as conn:
        rows = conn.execute(text("SELECT * FROM jobs ORDER BY created_at DESC LIMIT :limit"),
                            {"limit": max(1, min(limit, 200))}).mappings().all()
    return [serialize_job(row) for row in rows]


def queue_summary():
    with connect() as conn:
        rows = conn.execute(text("SELECT state,COUNT(*) AS count FROM jobs GROUP BY state")).mappings().all()
    counts = {row["state"]: row["count"] for row in rows}
    return {"counts": counts, "queued": counts.get("queued", 0),
            "running": counts.get("running", 0), "completed": counts.get("completed", 0),
            "failed": counts.get("failed", 0)}


def cancel_queued_job(job_id):
    with connect() as conn:
        result = conn.execute(text("""UPDATE jobs SET state='cancelled',
            status_message='Cancelled before dispatch.',updated_at=:updated_at
            WHERE id=:id AND state='queued'"""),
            {"updated_at": now_iso(), "id": job_id})
        row = conn.execute(text("SELECT * FROM jobs WHERE id=:id"),
                           {"id": job_id}).mappings().first()
    return serialize_job(row), result.rowcount == 1
