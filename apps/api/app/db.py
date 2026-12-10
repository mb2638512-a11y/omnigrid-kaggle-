import json
import sqlite3
from pathlib import Path
from datetime import datetime, timezone
from .config import settings

def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()

def connect() -> sqlite3.Connection:
    path = Path(settings.database_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=15)
    conn.row_factory = sqlite3.Row
    return conn

def init_db() -> None:
    with connect() as conn:
        conn.execute("""
        CREATE TABLE IF NOT EXISTS audit_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            event_type TEXT NOT NULL,
            actor TEXT NOT NULL DEFAULT 'system',
            resource TEXT,
            details_json TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL
        )""")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_audit_created ON audit_events(created_at)")
        conn.commit()

def audit(event_type: str, resource: str | None = None, details: dict | None = None) -> None:
    with connect() as conn:
        conn.execute(
            "INSERT INTO audit_events(event_type, resource, details_json, created_at) VALUES(?,?,?,?)",
            (event_type, resource, json.dumps(details or {}, separators=(",", ":")), now_iso()),
        )
        conn.commit()

def recent_events(limit: int = 50) -> list[dict]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT id,event_type,actor,resource,details_json,created_at FROM audit_events ORDER BY id DESC LIMIT ?",
            (max(1, min(limit, 200)),),
        ).fetchall()
    return [{**dict(row), "details": json.loads(row["details_json"])} for row in rows]
