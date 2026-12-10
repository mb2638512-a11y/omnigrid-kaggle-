"""Transparent capacity calculations; never treat unknown quotas as unlimited."""
from dataclasses import dataclass
from math import ceil


@dataclass(frozen=True)
class QuotaWindow:
    provider: str
    resource: str
    quota_hours: float | None
    window_hours: float = 168.0

    def __post_init__(self):
        if self.quota_hours is not None and self.quota_hours < 0:
            raise ValueError("quota_hours cannot be negative")
        if self.window_hours <= 0:
            raise ValueError("window_hours must be positive")


@dataclass(frozen=True)
class CapacityEstimate:
    provider: str
    resource: str
    quota_hours: float | None
    window_hours: float
    coverage_percent: float | None
    equivalent_continuous_workers: float | None
    additional_hours_needed: float | None
    status: str


def estimate_capacity(quota: QuotaWindow, target_hours: float | None = None) -> CapacityEstimate:
    """Estimate how much of a target weekly service window one quota can cover.

    A None quota is unknown, not zero and not infinity. Default target is one
    continuous worker for the full quota window.
    """
    target = quota.window_hours if target_hours is None else target_hours
    if target <= 0:
        raise ValueError("target_hours must be positive")
    if quota.quota_hours is None:
        return CapacityEstimate(quota.provider, quota.resource, None, quota.window_hours,
            None, None, None, "unknown")
    coverage = min(100.0, quota.quota_hours / target * 100.0)
    return CapacityEstimate(quota.provider, quota.resource, quota.quota_hours,
        quota.window_hours, coverage, quota.quota_hours / quota.window_hours,
        max(0.0, target - quota.quota_hours),
        "insufficient" if quota.quota_hours < target else "sufficient")


def workers_required(target_hours: float, per_worker_hours: float) -> int:
    """Theoretical independent quota pools required; not a quota-bypass mechanism."""
    if target_hours <= 0 or per_worker_hours <= 0:
        raise ValueError("hours must be positive")
    return ceil(target_hours / per_worker_hours)
