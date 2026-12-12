"""Shared provider adapter protocol for OMNIGRID.
Adapters must report unknown quotas honestly and never bypass provider controls.
"""
from __future__ import annotations
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Any, Protocol

class ErrorClass(StrEnum):
    AUTH = "AUTH"
    QUOTA = "QUOTA"
    CAPACITY = "CAPACITY"
    BILLING = "BILLING"
    POLICY = "POLICY"
    TRANSIENT = "TRANSIENT"
    USER_INPUT = "USER_INPUT"
    INTERNAL = "INTERNAL"

@dataclass
class QuotaMetric:
    name: str
    value: float | int | None
    unit: str
    scope: str
    observed_at: datetime | None
    source: str | None
    confidence: str = "verified"  # verified, estimated, unknown, stale
    reset_at: datetime | None = None

@dataclass
class ProviderCapabilities:
    batch_jobs: bool = False
    interactive_sessions: bool = False
    gpu: bool = False
    tpu: bool = False
    persistent_volumes: bool = False
    cancellation: bool = False
    preemption_possible: bool = False
    artifact_download: bool = False
    checkpointing: bool = False
    regions: list[str] = field(default_factory=list)

@dataclass
class CostEstimate:
    currency: str
    amount: float | None
    unit: str
    confidence: str
    expires_at: datetime | None = None
    details: dict[str, Any] = field(default_factory=dict)

class ComputeProvider(Protocol):
    provider_id: str
    async def validate_credentials(self, credentials: dict[str, Any]) -> dict[str, Any]: ...
    async def get_capabilities(self) -> ProviderCapabilities: ...
    async def get_quota_snapshot(self) -> list[QuotaMetric]: ...
    async def estimate_cost(self, request: dict[str, Any]) -> CostEstimate: ...
    async def submit_job(self, request: dict[str, Any], idempotency_key: str) -> dict[str, Any]: ...
    async def get_job(self, provider_job_id: str) -> dict[str, Any]: ...
    async def get_logs(self, provider_job_id: str, cursor: str | None = None) -> dict[str, Any]: ...
    async def cancel_job(self, provider_job_id: str) -> dict[str, Any]: ...
    async def download_artifacts(self, provider_job_id: str) -> list[dict[str, Any]]: ...
    async def checkpoint_upload(self, provider_job_id: str, source: str) -> dict[str, Any]: ...
    async def checkpoint_restore(self, checkpoint_id: str, destination: str) -> dict[str, Any]: ...
