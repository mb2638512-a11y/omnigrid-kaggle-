"""Authenticated API surface for the constrained operator planner."""
from __future__ import annotations
import hashlib
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from .config import settings
from .db import audit, list_jobs, list_workers, queue_summary
from .llm import LLMUnavailable
from .operator import create_operator_plan

router = APIRouter(prefix="/api/v1")

class OperatorGoal(BaseModel):
    goal: str = Field(min_length=3, max_length=2000)

@router.get("/operator/health")
async def operator_health():
    return {
        "configured": bool(settings.llm_base_url and settings.llm_model),
        "provider": "openai-compatible",
        "model": settings.llm_model if settings.llm_model else None,
        "execution_mode": "planning_only",
        "message": "LLM proposes structured plans; no provider or system actions are executed by this endpoint.",
    }

@router.post("/operator/plan")
async def operator_plan(request: OperatorGoal):
    jobs = list_jobs(50)
    workers = list_workers()
    snapshot = {
        "queue": queue_summary(),
        "workers": [
            {"worker_id": item.get("worker_id"), "role": item.get("role"),
             "health": item.get("health")}
            for item in workers
        ],
        "recent_jobs": [
            {"id": item.get("id"), "name": item.get("name"),
             "resource": item.get("resource"), "state": item.get("state")}
            for item in jobs
        ],
        "provider_policy": {
            "unknown_capacity_is_unavailable": True,
            "kaggle_dispatch_enabled": settings.kaggle_dispatch_enabled,
            "kaggle_auto_dispatch_enabled": settings.kaggle_auto_dispatch_enabled,
            "paid_actions_require_explicit_approval": True,
        },
    }
    try:
        plan = await create_operator_plan(request.goal, snapshot)
    except LLMUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    audit("operator.plan_created", details={
        "goal_sha256": hashlib.sha256(request.goal.encode("utf-8")).hexdigest(),
        "action_count": len(plan.actions),
        "confidence": plan.confidence,
    }, actor="operator-llm")
    return {"mode": "planning_only", "plan": plan.model_dump()}
