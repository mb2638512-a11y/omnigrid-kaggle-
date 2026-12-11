"""Small helper for checkpoint-aware, approved Kaggle notebook templates.

Example:
    from omnigrid_runtime import OmniGridRuntime
    runtime = OmniGridRuntime()
    runtime.restore_checkpoint("resume-state.bin")
    while training:
        train_one_step()
        if runtime.should_checkpoint():
            runtime.checkpoint(save_checkpoint)
        if runtime.should_stop():
            runtime.checkpoint(save_checkpoint)
            break

The template owns serialization: save_checkpoint() must return a local file path.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path
from datetime import datetime, timezone


class OmniGridRuntime:
    def __init__(self, context_path: str | Path | None = None):
        self.context_path = Path(context_path or Path(__file__).with_name("omnigrid-job.json"))
        if not self.context_path.is_file():
            raise RuntimeError("OMNIGRID job context file is missing")
        self.context = json.loads(self.context_path.read_text(encoding="utf-8"))
        self.started_monotonic = time.monotonic()
        self.max_runtime_seconds = max(60, int(self.context.get("max_runtime_minutes") or 1) * 60)
        self.total_runtime_minutes = max(1, int(self.context.get("total_runtime_minutes") or self.context.get("max_runtime_minutes") or 1))
        self.remaining_runtime_minutes = max(1, int(self.context.get("remaining_runtime_minutes") or self.total_runtime_minutes))
        self.safety_margin_seconds = min(600, max(30, int(self.max_runtime_seconds * 0.08)))
        self.checkpoint_interval_seconds = max(
            30, min(int(self.context.get("checkpoint_interval_seconds") or 300), 3600)
        )
        self.max_checkpoint_bytes = max(
            1, int(self.context.get("checkpoint_max_file_bytes") or 536870912)
        )
        self.last_checkpoint_monotonic = self.started_monotonic

    def remaining_seconds(self) -> int:
        elapsed = time.monotonic() - self.started_monotonic
        return max(0, int(self.max_runtime_seconds - elapsed))

    def should_stop(self) -> bool:
        return self.remaining_seconds() <= self.safety_margin_seconds

    def should_checkpoint(self) -> bool:
        return bool(self.context.get("checkpointing_enabled")) and (
            time.monotonic() - self.last_checkpoint_monotonic
            >= self.checkpoint_interval_seconds
        )

    def restore_checkpoint(self, destination: str | Path) -> bool:
        url = self.context.get("checkpoint_download_url")
        if not url:
            return False
        import requests

        target = Path(destination)
        if target.exists() and target.is_symlink():
            raise ValueError("Checkpoint destination cannot be a symlink")
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_name(target.name + ".omnigrid-part")
        total = 0
        try:
            with requests.get(url, stream=True, timeout=(15, 180)) as response:
                response.raise_for_status()
                with temporary.open("wb") as output:
                    for chunk in response.iter_content(chunk_size=1024 * 1024):
                        if not chunk:
                            continue
                        total += len(chunk)
                        if total > self.max_checkpoint_bytes:
                            raise ValueError("Checkpoint exceeds the configured size limit")
                        output.write(chunk)
            if total == 0:
                raise ValueError("Checkpoint download was empty")
            os.replace(temporary, target)
            return True
        finally:
            if temporary.exists():
                temporary.unlink()

    def upload_checkpoint(self, checkpoint_path: str | Path) -> str:
        upload = self.context.get("checkpoint_upload")
        if not self.context.get("checkpointing_enabled") or not isinstance(upload, dict):
            raise RuntimeError("Checkpoint uploads are not enabled for this Kaggle job")
        path = Path(checkpoint_path)
        if not path.is_file() or path.is_symlink():
            raise ValueError("Checkpoint must be a regular non-symlink file")
        size = path.stat().st_size
        if size <= 0 or size > self.max_checkpoint_bytes:
            raise ValueError("Checkpoint file is empty or exceeds the configured size limit")
        import requests

        with path.open("rb") as checkpoint_file:
            response = requests.post(
                upload["url"],
                data=upload["fields"],
                files={"file": (path.name, checkpoint_file, "application/octet-stream")},
                timeout=(15, 300),
            )
        if response.status_code not in (200, 201, 204):
            raise RuntimeError(
                f"Checkpoint upload failed with HTTP {response.status_code}: "
                f"{getattr(response, 'text', '')[:500]}"
            )
        uri = upload.get("uri") or self.context.get("checkpoint_uri")
        if not uri:
            raise RuntimeError("Checkpoint upload succeeded but no checkpoint URI was provided")
        manifest = {
            "schema_version": 1,
            "job_id": self.context.get("job_id"),
            "checkpoint_uri": uri,
            "size_bytes": size,
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        Path.cwd().joinpath("omnigrid-checkpoint.json").write_text(
            json.dumps(manifest, indent=2), encoding="utf-8"
        )
        self.last_checkpoint_monotonic = time.monotonic()
        return uri

    def _write_control_manifest(self, status: str, checkpoint_uri: str | None = None):
        if status not in {"checkpointed", "completed", "budget_exhausted"}:
            raise ValueError("Unsupported OMNIGRID control status")
        manifest = {
            "schema_version": 1,
            "job_id": self.context.get("job_id"),
            "status": status,
            "checkpoint_uri": checkpoint_uri,
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        Path.cwd().joinpath("omnigrid-control.json").write_text(
            json.dumps(manifest, indent=2), encoding="utf-8"
        )
        return manifest

    def prepare_continuation(self, save_callback) -> str:
        """Save and upload state, then mark this session ready for a new Kaggle session."""
        checkpoint_uri = self.upload_checkpoint(save_callback())
        remaining_after_session = max(0, self.remaining_runtime_minutes - int(self.context.get("max_runtime_minutes") or 0))
        status = "checkpointed" if remaining_after_session > 0 else "budget_exhausted"
        manifest = self._write_control_manifest(status, checkpoint_uri)
        manifest["remaining_runtime_minutes"] = remaining_after_session
        Path.cwd().joinpath("omnigrid-control.json").write_text(
            json.dumps(manifest, indent=2), encoding="utf-8"
        )
        return checkpoint_uri

    def mark_completed(self):
        """Explicitly tell OMNIGRID that the logical workload is complete."""
        return self._write_control_manifest("completed")

    def checkpoint(self, save_callback) -> str:
        """Upload a periodic checkpoint without declaring the logical workload complete."""
        checkpoint_path = save_callback()
        return self.upload_checkpoint(checkpoint_path)
