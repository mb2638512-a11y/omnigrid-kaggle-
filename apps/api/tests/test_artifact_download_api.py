from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from fastapi.testclient import TestClient

from app.config import settings
from app.db import create_job, create_execution_attempt, finish_execution_attempt, init_db, mark_execution_attempt_submitted
from app.main import app
from app.storage import S3ArtifactStore


def test_artifact_download_only_serves_uri_recorded_on_attempt(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "database_url", None)
    monkeypatch.setattr(settings, "database_path", str(tmp_path / "artifact-download.sqlite3"))
    init_db()
    job_id = str(uuid4())
    create_job({
        "id": job_id,
        "idempotency_key": f"artifact-download-{job_id}",
        "name": "artifact-download",
        "resource": "gpu",
        "payload": {},
        "max_runtime_minutes": 30,
        "max_cost_usd": 0,
        "created_at": datetime.now(timezone.utc).isoformat(),
    })
    attempt, _ = create_execution_attempt(job_id, "kaggle", f"artifact-attempt-{job_id}")
    mark_execution_attempt_submitted(attempt["id"], "test-owner/test-kernel")
    finish_execution_attempt(
        attempt["id"], "succeeded",
        result={"artifacts": ["s3://omnigrid-artifacts/kaggle/test-owner/test-kernel/outputs/result.txt"]},
    )

    def fake_download(self, uri, destination):
        assert uri.startswith("s3://omnigrid-artifacts/")
        Path(destination).write_text("artifact bytes")
        return Path(destination)

    monkeypatch.setattr(S3ArtifactStore, "__init__", lambda self: None)
    monkeypatch.setattr(S3ArtifactStore, "download_uri", fake_download)
    client = TestClient(app)
    response = client.get(f"/api/v1/jobs/{job_id}/attempts/{attempt['id']}/artifacts/0")
    assert response.status_code == 200
    assert response.content == b"artifact bytes"
    assert "result.txt" in response.headers["content-disposition"]

    missing = client.get(f"/api/v1/jobs/{job_id}/attempts/{attempt['id']}/artifacts/1")
    assert missing.status_code == 404
