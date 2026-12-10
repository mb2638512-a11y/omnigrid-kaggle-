import json, sqlite3
from pathlib import Path
from datetime import datetime, timezone
from .config import settings

def now_iso():
    return datetime.now(timezone.utc).isoformat()

def connect():
    path=Path(settings.database_path); path.parent.mkdir(parents=True, exist_ok=True)
    conn=sqlite3.connect(path, timeout=15); conn.row_factory=sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    return conn

def init_db():
    with connect() as conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS audit_events (
        id INTEGER PRIMARY KEY AUTOINCREMENT, event_type TEXT NOT NULL,
        actor TEXT NOT NULL DEFAULT 'system', resource TEXT,
        details_json TEXT NOT NULL DEFAULT '{}', created_at TEXT NOT NULL)""")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_audit_created ON audit_events(created_at)")
        conn.execute("""CREATE TABLE IF NOT EXISTS jobs (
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
        updated_at TEXT NOT NULL)""")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_jobs_state_created ON jobs(state,created_at)")
        conn.commit()

def audit(event_type, resource=None, details=None):
    with connect() as conn:
        conn.execute("INSERT INTO audit_events(event_type,resource,details_json,created_at) VALUES(?,?,?,?)",
        (event_type,resource,json.dumps(details or {},separators=(",",":")),now_iso()))
        conn.commit()

def recent_events(limit=50):
    with connect() as conn:
        rows=conn.execute("SELECT * FROM audit_events ORDER BY id DESC LIMIT ?",(max(1,min(limit,200)),)).fetchall()
    return [{**dict(r),"details":json.loads(r["details_json"])} for r in rows]

def create_job(job):
    """Persist a job before acknowledging it; duplicate idempotency keys return the original job."""
    with connect() as conn:
        conn.execute("""INSERT OR IGNORE INTO jobs
        (id,idempotency_key,name,resource,payload_json,max_runtime_minutes,max_cost_usd,
         checkpoint_uri,state,status_message,created_at,updated_at)
        VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
        (job["id"],job["idempotency_key"],job["name"],job["resource"],
         json.dumps(job["payload"],separators=(",",":")),job.get("max_runtime_minutes"),
         job.get("max_cost_usd"),job.get("checkpoint_uri"),"queued",
         "Persisted in queue; no provider has been assigned yet.",job["created_at"],job["created_at"]))
        row=conn.execute("SELECT * FROM jobs WHERE idempotency_key=?",(job["idempotency_key"],)).fetchone()
    return serialize_job(row), row["id"] == job["id"]

def serialize_job(row):
    if row is None:
        return None
    result=dict(row)
    result["payload"]=json.loads(result.pop("payload_json"))
    return result

def get_job(job_id):
    with connect() as conn:
        return serialize_job(conn.execute("SELECT * FROM jobs WHERE id=?",(job_id,)).fetchone())

def list_jobs(limit=50):
    with connect() as conn:
        rows=conn.execute("SELECT * FROM jobs ORDER BY created_at DESC LIMIT ?",(max(1,min(limit,200)),)).fetchall()
    return [serialize_job(row) for row in rows]

def queue_summary():
    with connect() as conn:
        rows=conn.execute("SELECT state,COUNT(*) AS count FROM jobs GROUP BY state").fetchall()
    counts={row["state"]:row["count"] for row in rows}
    return {"counts":counts,"queued":counts.get("queued",0),"running":counts.get("running",0),
            "completed":counts.get("completed",0),"failed":counts.get("failed",0)}

def cancel_queued_job(job_id):
    with connect() as conn:
        cur=conn.execute("UPDATE jobs SET state='cancelled',status_message='Cancelled before dispatch.',updated_at=? WHERE id=? AND state='queued'",
                         (now_iso(),job_id))
        row=conn.execute("SELECT * FROM jobs WHERE id=?",(job_id,)).fetchone()
    return serialize_job(row), cur.rowcount == 1
