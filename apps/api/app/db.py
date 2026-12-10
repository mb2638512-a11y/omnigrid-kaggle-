import json, sqlite3
from pathlib import Path
from datetime import datetime, timezone
from .config import settings

def now_iso():
    return datetime.now(timezone.utc).isoformat()

def connect():
    path=Path(settings.database_path); path.parent.mkdir(parents=True, exist_ok=True)
    conn=sqlite3.connect(path, timeout=15); conn.row_factory=sqlite3.Row
    return conn

def init_db():
    with connect() as conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS audit_events (
        id INTEGER PRIMARY KEY AUTOINCREMENT, event_type TEXT NOT NULL,
        actor TEXT NOT NULL DEFAULT 'system', resource TEXT,
        details_json TEXT NOT NULL DEFAULT '{}', created_at TEXT NOT NULL)""")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_audit_created ON audit_events(created_at)")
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
