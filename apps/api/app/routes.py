import json
import mimetypes
import shutil
import tempfile
from pathlib import Path
from urllib.parse import urlparse
import re
import hmac
from uuid import uuid4
from datetime import datetime, timezone
from typing import Literal
from fastapi import APIRouter, HTTPException, Query, Header, Depends
from fastapi.responses import FileResponse
from starlette.background import BackgroundTask
from pydantic import BaseModel, Field, field_validator
from .config import settings
from .capacity import QuotaWindow, estimate_capacity
from .kaggle_cli import cli
from .placement import plan_placement
from .providers.base import ResourceKind, WorkloadRequest
from .providers.kaggle import KaggleKernelProvider
from .storage import S3ArtifactStore
from .db import (audit, recent_events, create_job, get_job, list_jobs,
                 queue_summary, cancel_queued_job, list_workers, list_execution_attempts,
                 create_execution_attempt, claim_execution_attempt, mark_execution_attempt_submitted,
                 mark_execution_attempt_running, finish_execution_attempt)

async def require_api_access(authorization: str | None = Header(default=None)):
    """Temporary single-token production gate; replace with tenant auth before public launch."""
    if settings.environment.lower() not in {"prod", "production"}:
        return
    expected=settings.api_access_token
    if not expected:
        raise HTTPException(503,"Production API access token is not configured.")
    scheme, _, supplied=(authorization or "").partition(" ")
    if scheme.lower() != "bearer" or not hmac.compare_digest(supplied, expected):
        raise HTTPException(401,"Valid bearer token required.")

router=APIRouter(prefix="/api/v1", dependencies=[Depends(require_api_access)])
KERNEL_REF=re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")

class JobSubmission(BaseModel):
    name: str = Field(min_length=2, max_length=100)
    resource: Literal["cpu","gpu","tpu"]
    payload: dict = Field(default_factory=dict)
    max_runtime_minutes: int | None = Field(default=None, ge=1, le=10080)
    max_cost_usd: float | None = Field(default=None, ge=0, le=100000)
    checkpoint_uri: str | None = Field(default=None, max_length=2048)

    @field_validator("payload")
    @classmethod
    def payload_must_be_bounded(cls, value):
        if len(json.dumps(value, separators=(",",":")).encode("utf-8")) > 16384:
            raise ValueError("payload must be at most 16 KiB")
        return value

@router.get("/kaggle/status")
async def kaggle_status():
    installed = bool(cli.executable)
    auto_dispatch = bool(
        settings.kaggle_dispatch_enabled and settings.kaggle_auto_dispatch_enabled
    )
    templates = {
        "cpu": bool(settings.kaggle_cpu_template_id),
        "gpu": bool(settings.kaggle_gpu_template_id and settings.kaggle_gpu_accelerator),
        "tpu": bool(settings.kaggle_tpu_template_id and settings.kaggle_tpu_accelerator),
    }
    return {
        "provider": "kaggle",
        "cli_installed": installed,
        "credentials_configured": cli.configured(),
        "connection": "not_checked",
        "auto_dispatch_enabled": auto_dispatch,
        "approved_templates_configured": templates,
        "capabilities": {
            "authentication": "not_checked",
            "kernel_list": "available" if installed else "unavailable",
            "kernel_status": "cli_supported" if installed else "unavailable",
            "kernel_logs": "cli_supported" if installed else "unavailable",
            "kernel_push": "enabled_by_server_configuration" if settings.kaggle_dispatch_enabled else "disabled_by_server_configuration",
            "automatic_scheduler": "enabled" if auto_dispatch else "disabled",
            "quota": "queryable_via_official_cli_not_checked",
            "interactive_session_start_stop": "not_exposed_by_verified_cli_contract",
        },
        "message": "Kaggle dispatch is opt-in. Automatic GPU/TPU dispatch additionally requires verified quota, approved templates, a zero-dollar budget and a session-bounded runtime.",
    }


@router.get("/kaggle/quota")
async def kaggle_quota(resource: Literal["cpu", "gpu", "tpu"] = Query("gpu")):
    """Read weekly accelerator quota; unknown stays unknown if CLI/account data is unavailable."""
    snapshot = await KaggleKernelProvider().read_quota(ResourceKind(resource))
    return {
        "provider": snapshot.provider,
        "resource": snapshot.resource.value,
        "verified": snapshot.confidence.value == "verified",
        "confidence": snapshot.confidence.value,
        "limit_hours": snapshot.limit_hours,
        "used_hours": snapshot.consumed_hours,
        "remaining_hours": snapshot.available_hours,
        "refresh_at": snapshot.window_resets_at.isoformat() if snapshot.window_resets_at else None,
        "observed_at": snapshot.observed_at.isoformat(),
        "source": snapshot.source,
    }

@router.get("/kaggle/capacity")
async def kaggle_capacity():
    """Report verified weekly accelerator capacity against a continuous 168-hour target."""
    provider = KaggleKernelProvider()
    resources = []
    for resource in (ResourceKind.CPU, ResourceKind.GPU, ResourceKind.TPU):
        snapshot = await provider.read_quota(resource)
        estimate = estimate_capacity(QuotaWindow(
            provider="kaggle",
            resource=resource.value,
            quota_hours=snapshot.limit_hours
                if snapshot.confidence.value == "verified" else None,
            window_hours=168.0,
        ))
        session_cap = (
            settings.kaggle_max_tpu_minutes
            if resource == ResourceKind.TPU
            else settings.kaggle_max_cpu_gpu_minutes
        )
        resources.append({
            "resource": resource.value,
            "quota_verified": snapshot.confidence.value == "verified",
            "quota_limit_hours": snapshot.limit_hours,
            "quota_used_hours": snapshot.consumed_hours,
            "quota_remaining_hours": snapshot.available_hours,
            "quota_resets_at": snapshot.window_resets_at.isoformat()
                if snapshot.window_resets_at else None,
            "weekly_continuous_coverage_percent": estimate.coverage_percent,
            "equivalent_continuous_workers": estimate.equivalent_continuous_workers,
            "additional_hours_for_one_continuous_worker": estimate.additional_hours_needed,
            "max_single_session_minutes": session_cap,
            "status": estimate.status,
        })
    return {
        "provider": "kaggle",
        "window_hours": 168,
        "target": "one continuous worker, 24 hours/day for 7 days",
        "resources": resources,
        "note": "Quota is account-specific and may change. Coverage is an estimate from the official quota snapshot, not a guarantee of availability.",
    }


@router.post("/kaggle/diagnostics")
async def kaggle_diagnostics():
    if not cli.executable:
        return {"provider":"kaggle","cli_installed":False,"credentials_configured":cli.configured(),
          "authenticated":None,"message":"Kaggle CLI is not installed on this API host."}
    version=await cli.run(["--version"])
    auth=await cli.run(["kernels","list","--mine","--page","1"],60)
    audit("kaggle.diagnostics","provider:kaggle",{"authenticated":auth.ok,"version_check_ok":version.ok})
    return {"provider":"kaggle","cli_installed":True,"credentials_configured":cli.configured(),
      "authenticated":auth.ok,"cli_version":version.stdout.strip() if version.ok else None,
      "capabilities":{"kernel_list":"verified" if auth.ok else "failed","kernel_status":"cli_supported",
      "kernel_logs":"cli_supported","kernel_push":"supported_but_not_enabled","quota":"not_verified",
      "interactive_session_start_stop":"not_exposed_by_verified_cli_contract"},
      "message":"Authentication check succeeded." if auth.ok else "Authentication failed; verify server-side credentials.",
      "error":None if auth.ok else (auth.stderr or auth.stdout)[-1500:]}

@router.get("/kaggle/kernels")
async def list_kernels(page:int=Query(1,ge=1,le=100)):
    r=await cli.run(["kernels","list","--mine","--page",str(page)],60)
    if not r.ok: raise HTTPException(503,detail={"message":"Kaggle kernel listing failed","stderr":r.stderr[-1500:]})
    audit("kaggle.kernels.list","provider:kaggle",{"page":page})
    return {"page":page,"output":r.stdout}

@router.get("/kaggle/kernels/{owner}/{slug}/status")
async def kernel_status(owner:str,slug:str):
    ref=f"{owner}/{slug}"
    if not KERNEL_REF.fullmatch(ref): raise HTTPException(400,"Invalid Kaggle kernel reference")
    r=await cli.run(["kernels","status",ref],60)
    if not r.ok: raise HTTPException(503,detail={"message":"Kernel status lookup failed","stderr":r.stderr[-1500:]})
    return {"kernel":ref,"output":r.stdout}

@router.get("/kaggle/kernels/{owner}/{slug}/logs")
async def kernel_logs(owner:str,slug:str):
    ref=f"{owner}/{slug}"
    if not KERNEL_REF.fullmatch(ref): raise HTTPException(400,"Invalid Kaggle kernel reference")
    r=await cli.run(["kernels","logs",ref],60)
    if not r.ok: raise HTTPException(503,detail={"message":"Kernel logs unavailable","stderr":r.stderr[-1500:]})
    return {"kernel":ref,"output":r.stdout}

@router.post("/jobs", status_code=202)
async def submit_job(request: JobSubmission, idempotency_key: str = Header(min_length=8, max_length=128)):
    """Accept a workload request durably; dispatch is a separate, not-yet-enabled phase."""
    now=datetime.now(timezone.utc).isoformat()
    job, created=create_job({"id":str(uuid4()),"idempotency_key":idempotency_key,
        "name":request.name,"resource":request.resource,"payload":request.payload,
        "max_runtime_minutes":request.max_runtime_minutes,"max_cost_usd":request.max_cost_usd,
        "checkpoint_uri":request.checkpoint_uri,"created_at":now})
    if not created and (job["name"] != request.name or job["resource"] != request.resource
        or job["payload"] != request.payload
        or job["max_runtime_minutes"] != request.max_runtime_minutes
        or job["max_cost_usd"] != request.max_cost_usd
        or job["checkpoint_uri"] != request.checkpoint_uri):
        raise HTTPException(409,"Idempotency key was already used for a different workload.")
    if created:
        audit("job.accepted",job["id"],{"resource":job["resource"],"state":job["state"]})
    return {"job":job,"created":created,"dispatch_enabled":False,
            "message":"Job safely stored. It remains queued until a verified provider adapter and scheduler are enabled."}

@router.get("/jobs")
async def jobs(limit:int=Query(50,ge=1,le=200)):
    return {"items":list_jobs(limit),"queue":queue_summary(),"dispatch_enabled":False}

@router.get("/jobs/{job_id}")
async def job_detail(job_id:str):
    job=get_job(job_id)
    if not job: raise HTTPException(404,"Job not found")
    return {"job":job,"dispatch_enabled":False}


@router.get("/jobs/{job_id}/attempts")
async def job_attempts(job_id: str):
    if not get_job(job_id):
        raise HTTPException(404, "Job not found")
    return {"items": list_execution_attempts(job_id),
            "message": "Execution attempts are recorded when a verified provider dispatcher is enabled."}


@router.post("/jobs/{job_id}/dispatch")
async def dispatch_job(job_id: str):
    """Operator-triggered Kaggle session submission with quota-aware continuation."""
    if not settings.kaggle_dispatch_enabled:
        raise HTTPException(503, "Kaggle dispatch is disabled by server configuration.")
    job = get_job(job_id)
    if job is None:
        raise HTTPException(404, "Job not found.")
    if job["state"] not in {"queued", "failed"}:
        raise HTTPException(409, "Only queued or checkpointed jobs can be dispatched.")
    if job["resource"] not in {"cpu", "gpu", "tpu"}:
        raise HTTPException(409, "Unsupported Kaggle compute resource.")
    total_runtime = job.get("max_runtime_minutes")
    if not isinstance(total_runtime, int) or total_runtime <= 0:
        raise HTTPException(409, "A finite maximum runtime is required.")
    if job["max_cost_usd"] != 0:
        raise HTTPException(409, "Manual Kaggle dispatch requires an explicit zero-dollar budget.")
    template_id = (job.get("payload") or {}).get("template_id")
    if not template_id:
        raise HTTPException(409, "Job payload must reference an approved template_id.")
    if not cli.executable or not cli.configured():
        raise HTTPException(503, "Kaggle CLI or server-side credentials are unavailable.")
    if not settings.kaggle_kernel_template_root or not settings.kaggle_kernel_owner:
        raise HTTPException(503, "Kaggle template root and kernel owner are not configured.")

    attempts = list_execution_attempts(job_id)
    active = next((item for item in attempts if item["status"] in
                   {"prepared", "submitted", "running", "unknown"}), None)
    if active and active["status"] in {"submitted", "running"}:
        return {"job_id": job_id, "attempt": active, "submitted": True,
                "message": "This job already has an active Kaggle execution."}

    remaining_runtime = total_runtime
    checkpoint_uri = job.get("checkpoint_uri")
    previous = attempts[0] if attempts else None
    if previous and previous["status"] == "succeeded":
        previous_result = previous.get("result") or {}
        previous_control = previous_result.get("control") or {}
        if previous_control.get("status") != "checkpointed":
            raise HTTPException(409, "Previous Kaggle attempt did not produce a resumable checkpoint.")
        remaining_runtime = int(previous_result.get("remaining_runtime_minutes") or 0)
        checkpoint_uri = previous_control.get("checkpoint_uri") or previous_result.get("checkpoint_uri")
    if remaining_runtime <= 0:
        raise HTTPException(409, "No logical runtime budget remains for another Kaggle session.")

    provider = KaggleKernelProvider()
    resource = ResourceKind(job["resource"])
    quota = await provider.read_quota(resource)
    if quota.confidence.value != "verified" or quota.available_hours is None:
        raise HTTPException(409, "Kaggle quota is unknown; this job remains queued.")
    max_session = (
        settings.kaggle_max_tpu_minutes
        if resource == ResourceKind.TPU else settings.kaggle_max_cpu_gpu_minutes
    )
    session_runtime = min(remaining_runtime, max_session, int(quota.available_hours * 60))
    if session_runtime <= 0:
        raise HTTPException(409, "Verified Kaggle quota is insufficient for a session.")
    if remaining_runtime > session_runtime and not settings.kaggle_checkpointing_enabled:
        raise HTTPException(409, "This workload needs multiple sessions; enable checkpointing and use a reviewed resumable template.")
    if resource == ResourceKind.CPU and not settings.kaggle_cpu_template_id:
        raise HTTPException(503, "KAGGLE_CPU_TEMPLATE_ID must be explicitly configured.")
    if resource == ResourceKind.GPU and not settings.kaggle_gpu_accelerator:
        raise HTTPException(503, "KAGGLE_GPU_ACCELERATOR must be explicitly configured.")
    if resource == ResourceKind.TPU and not settings.kaggle_tpu_accelerator:
        raise HTTPException(503, "KAGGLE_TPU_ACCELERATOR must be explicitly configured.")

    attempt_number = active["attempt_number"] if active else len(attempts) + 1
    key = active["provider_idempotency_key"] if active else f"omnigrid:{job_id}:attempt:{attempt_number}"
    workload = WorkloadRequest(
        job_id=job_id,
        resource=resource,
        max_runtime_minutes=session_runtime,
        max_cost_usd=job["max_cost_usd"],
        checkpoint_uri=checkpoint_uri,
        idempotency_key=key,
        template_id=template_id,
        payload=job.get("payload") or {},
        total_runtime_minutes=total_runtime,
        remaining_runtime_minutes=remaining_runtime,
    )
    try:
        provider.validate_workload(workload)
    except Exception as exc:
        raise HTTPException(409, f"Provider template preflight failed: {str(exc)[:500]}")

    dispatcher_id = f"operator-dispatch:{uuid4()}"
    attempt, _ = create_execution_attempt(job_id, "kaggle", key, worker_id=dispatcher_id)
    if attempt["status"] not in {"prepared", "unknown"}:
        return {"job_id": job_id, "attempt": attempt, "submitted": False}
    claimed = claim_execution_attempt(attempt["id"], dispatcher_id)
    if claimed is None:
        raise HTTPException(
            409,
            "Another dispatcher currently holds the execution attempt lease. Retry after it expires or finishes.",
        )
    try:
        execution = await provider.submit(workload)
        submission_result = dict(execution.metadata or {})
        submission_result.update({
            "total_runtime_minutes": total_runtime,
            "session_runtime_minutes": session_runtime,
            "remaining_runtime_minutes": max(0, remaining_runtime - session_runtime),
        })
        saved = mark_execution_attempt_submitted(
            attempt["id"], execution.execution_id,
            worker_id=dispatcher_id, result=submission_result,
        )
        audit("job.kaggle.submitted", job_id, {
            "attempt_id": attempt["id"], "kernel_ref": execution.execution_id,
            "session_runtime_minutes": session_runtime,
            "remaining_runtime_minutes": max(0, remaining_runtime - session_runtime),
            "quota_remaining_hours_at_submit": quota.available_hours,
        }, actor="operator")
        return {
            "job_id": job_id, "attempt": saved, "submitted": True,
            "message": "Kaggle accepted or reconciled the private kernel session.",
        }
    except Exception as exc:
        try:
            finish_execution_attempt(
                attempt["id"], "unknown", error_message=str(exc), worker_id=dispatcher_id
            )
        except ValueError:
            audit("job.kaggle.dispatcher_lease_lost", job_id, {
                "attempt_id": attempt["id"], "reason": str(exc)[:1000],
            }, actor="operator")
            raise HTTPException(
                409,
                "Dispatcher lease expired or was taken over. Another dispatcher must reconcile the provider status.",
            )
        audit("job.kaggle.submission_unknown", job_id, {
            "attempt_id": attempt["id"], "reason": str(exc)[:1000],
        }, actor="operator")
        raise HTTPException(
            502,
            "Kaggle submission outcome is uncertain. The attempt is retained for idempotent reconciliation; do not create a duplicate job.",
        )


@router.post("/jobs/{job_id}/attempts/{attempt_id}/refresh")
async def refresh_job_attempt(job_id: str, attempt_id: str):
    job = get_job(job_id)
    if job is None:
        raise HTTPException(404, "Job not found.")
    attempt = next((item for item in list_execution_attempts(job_id)
                    if item["id"] == attempt_id), None)
    if attempt is None:
        raise HTTPException(404, "Execution attempt not found for this job.")
    if not attempt.get("provider_execution_id"):
        raise HTTPException(409, "Attempt has no confirmed provider reference; use the dispatch endpoint to reconcile it.")
    status = await KaggleKernelProvider().get_status(attempt["provider_execution_id"])
    if status.state == "running":
        attempt = mark_execution_attempt_running(attempt_id)
    elif status.state == "completed":
        result_data = attempt.get("result") or {}
        if not result_data.get("artifact_collection_complete"):
            try:
                collected = await KaggleKernelProvider().collect_outputs_with_control(
                    attempt["provider_execution_id"]
                )
                result_data["artifacts"] = collected["artifacts"]
                result_data["control"] = collected.get("control")
                result_data["artifact_collection_complete"] = True
                result_data.pop("artifact_collection_error", None)
            except Exception as exc:
                result_data["artifact_collection_complete"] = False
                result_data["artifact_collection_error"] = str(exc)[:1000]
            control = result_data.get("control") or {}
            remaining = int(result_data.get("remaining_runtime_minutes") or 0)
            if control.get("status") == "checkpointed" and remaining > 0:
                if (settings.kaggle_checkpointing_enabled
                        and control.get("job_id") == job_id
                        and control.get("checkpoint_uri") == result_data.get("checkpoint_uri")):
                    attempt = finish_execution_attempt(
                        attempt_id, "succeeded", result=result_data,
                        job_state_override="queued",
                    )
                else:
                    attempt = finish_execution_attempt(
                        attempt_id, "failed",
                        error_message="Checkpoint manifest or remaining runtime could not be verified.",
                        result=result_data,
                    )
            elif control.get("status") == "budget_exhausted" or (
                remaining > 0 and control.get("status") != "completed"
            ):
                attempt = finish_execution_attempt(
                    attempt_id, "failed",
                    error_message="Kaggle session ended without a valid continuation or completion manifest.",
                    result=result_data,
                )
            else:
                attempt = finish_execution_attempt(attempt_id, "succeeded", result=result_data)
    elif status.state == "failed":
        attempt = finish_execution_attempt(attempt_id, "failed", error_message=status.message)
    return {"job_id": job_id, "attempt": attempt, "provider_status": status.state,
            "message": status.message}



@router.get("/jobs/{job_id}/attempts/{attempt_id}/artifacts/{artifact_index}")
async def download_attempt_artifact(job_id: str, attempt_id: str, artifact_index: int):
    """Stream only an artifact URI already recorded on this job attempt."""
    if artifact_index < 0:
        raise HTTPException(404, "Artifact not found.")
    if get_job(job_id) is None:
        raise HTTPException(404, "Job not found.")
    attempt = next((item for item in list_execution_attempts(job_id)
                    if item["id"] == attempt_id), None)
    if attempt is None:
        raise HTTPException(404, "Execution attempt not found.")
    artifacts = (attempt.get("result") or {}).get("artifacts") or []
    if artifact_index >= len(artifacts):
        raise HTTPException(404, "Artifact not found.")
    uri = artifacts[artifact_index]
    filename = Path(urlparse(uri).path).name
    if not filename or filename in {".", ".."}:
        raise HTTPException(400, "Artifact filename is invalid.")
    directory = tempfile.mkdtemp(prefix="omnigrid-artifact-download-")
    destination = Path(directory) / filename
    try:
        S3ArtifactStore().download_uri(uri, destination)
    except Exception:
        shutil.rmtree(directory, ignore_errors=True)
        raise HTTPException(502, "Artifact download failed.")
    return FileResponse(
        destination,
        filename=filename,
        media_type=mimetypes.guess_type(filename)[0] or "application/octet-stream",
        background=BackgroundTask(shutil.rmtree, directory, ignore_errors=True),
    )

@router.post("/jobs/{job_id}/cancel")
async def cancel_job(job_id:str):
    job,changed=cancel_queued_job(job_id)
    if not job: raise HTTPException(404,"Job not found")
    if changed: audit("job.cancelled",job_id,{"state":"cancelled"})
    return {"job":job,"cancelled":changed}

@router.get("/audit")
async def audit_log(limit:int=Query(50,ge=1,le=200)):
    return {"items":recent_events(limit)}


@router.get("/scheduler/preview")
async def scheduler_preview(limit: int = Query(50, ge=1, le=200)):
    """Read-only placement preview. Empty provider snapshots intentionally fail closed."""
    queued = [job for job in list_jobs(limit) if job["state"] == "queued"]
    decisions = [
        {"job_id": job["id"], **plan_placement(job, offers=[], quotas=[])}
        for job in queued
    ]
    return {
        "dispatch_enabled": False,
        "provider_capacity": "not_configured",
        "items": decisions,
        "message": "Preview only. No provider capacity or quota is currently verified; no jobs were submitted.",
    }


@router.get("/scheduler/workers")
async def scheduler_workers():
    """Expose worker liveness from database heartbeats; stale workers are not considered healthy."""
    items = list_workers(stale_after_seconds=30)
    return {
        "items": items,
        "online": sum(1 for item in items if item["health"] == "online"),
        "stale": sum(1 for item in items if item["health"] == "stale"),
        "offline": sum(1 for item in items if item["health"] == "offline"),
        "dispatch_enabled": bool(
            settings.kaggle_dispatch_enabled and settings.kaggle_auto_dispatch_enabled
        ),
    }
