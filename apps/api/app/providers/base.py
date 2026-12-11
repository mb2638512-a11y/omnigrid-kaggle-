"""Provider-neutral contracts. Implementations must use documented provider APIs."""
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Protocol


class ResourceKind(StrEnum):
    CPU = "cpu"
    GPU = "gpu"
    TPU = "tpu"


class QuotaConfidence(StrEnum):
    VERIFIED = "verified"
    ESTIMATED = "estimated"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class QuotaSnapshot:
    provider: str
    account_ref: str
    resource: ResourceKind
    limit_hours: float | None
    consumed_hours: float | None
    available_hours: float | None
    window_resets_at: datetime | None
    observed_at: datetime
    confidence: QuotaConfidence
    source: str

    def __post_init__(self):
        values = (self.limit_hours, self.consumed_hours, self.available_hours)
        if any(value is not None and value < 0 for value in values):
            raise ValueError("quota hour values cannot be negative")
        if self.confidence == QuotaConfidence.UNKNOWN and any(v is not None for v in values):
            raise ValueError("unknown quota snapshots must not contain fabricated numeric values")


@dataclass(frozen=True)
class CapacityOffer:
    provider: str
    resource: ResourceKind
    accelerator: str | None
    cpu_cores: float | None
    memory_gib: float | None
    accelerator_memory_gib: float | None
    region: str | None
    available: bool
    observed_at: datetime
    limitations: tuple[str, ...] = ()
    cost_per_hour_usd: float | None = None

    def __post_init__(self):
        if self.cost_per_hour_usd is not None and self.cost_per_hour_usd < 0:
            raise ValueError("hourly cost cannot be negative")


@dataclass(frozen=True)
class WorkloadRequest:
    job_id: str
    resource: ResourceKind
    min_cpu_cores: float | None = None
    min_memory_gib: float | None = None
    min_accelerator_memory_gib: float | None = None
    max_runtime_minutes: int | None = None
    max_cost_usd: float | None = None
    checkpoint_uri: str | None = None
    idempotency_key: str | None = None
    template_id: str | None = None
    payload: dict | None = None
    total_runtime_minutes: int | None = None
    remaining_runtime_minutes: int | None = None


@dataclass(frozen=True)
class ExecutionRef:
    provider: str
    execution_id: str
    submitted_at: datetime
    metadata: dict | None = None


@dataclass(frozen=True)
class ExecutionStatus:
    execution_id: str
    state: str
    started_at: datetime | None = None
    finished_at: datetime | None = None
    message: str | None = None


class ComputeProvider(Protocol):
    """Conformance contract for a provider adapter.

    An adapter must return unknown quota when it cannot verify the value.
    Unsupported capabilities must fail explicitly rather than emulate controls.
    """

    name: str

    async def capabilities(self) -> dict: ...
    async def discover_capacity(self) -> list[CapacityOffer]: ...
    async def read_quota(self, resource: ResourceKind) -> QuotaSnapshot: ...
    async def submit(self, workload: WorkloadRequest) -> ExecutionRef: ...
    async def get_status(self, execution_id: str) -> ExecutionStatus: ...
    async def get_logs(self, execution_id: str) -> str: ...
    async def cancel(self, execution_id: str) -> bool: ...
    async def collect_outputs(self, execution_id: str) -> list[str]: ...
