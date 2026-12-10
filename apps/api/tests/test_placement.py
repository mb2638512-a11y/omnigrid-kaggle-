from datetime import datetime, timezone

from app.placement import plan_placement
from app.providers.base import (
    CapacityOffer,
    QuotaConfidence,
    QuotaSnapshot,
    ResourceKind,
)


NOW = datetime.now(timezone.utc)


def offer(**overrides):
    values = {
        "provider": "test-provider",
        "resource": ResourceKind.GPU,
        "accelerator": "T4",
        "cpu_cores": 4,
        "memory_gib": 16,
        "accelerator_memory_gib": 16,
        "region": "test",
        "available": True,
        "observed_at": NOW,
        "cost_per_hour_usd": 0,
    }
    values.update(overrides)
    return CapacityOffer(**values)


def quota(**overrides):
    values = {
        "provider": "test-provider",
        "account_ref": "test-account",
        "resource": ResourceKind.GPU,
        "limit_hours": 10,
        "consumed_hours": 2,
        "available_hours": 8,
        "window_resets_at": None,
        "observed_at": NOW,
        "confidence": QuotaConfidence.VERIFIED,
        "source": "integration-test",
    }
    values.update(overrides)
    return QuotaSnapshot(**values)


def job(**overrides):
    values = {
        "id": "job-1",
        "resource": "gpu",
        "payload": {"min_cpu_cores": 2, "min_memory_gib": 8},
        "max_runtime_minutes": 60,
        "max_cost_usd": 0,
    }
    values.update(overrides)
    return values


def test_placement_accepts_only_verified_capacity_quota_and_cost():
    result = plan_placement(job(), [offer()], [quota()])
    assert result["state"] == "eligible_for_review"
    assert result["provider"] == "test-provider"
    assert result["estimated_cost_usd"] == 0


def test_unknown_quota_is_never_treated_as_available():
    unknown = quota(
        confidence=QuotaConfidence.UNKNOWN,
        limit_hours=None,
        consumed_hours=None,
        available_hours=None,
    )
    result = plan_placement(job(), [offer()], [unknown])
    assert result["state"] == "blocked"


def test_unknown_price_is_blocked():
    result = plan_placement(job(max_cost_usd=10), [offer(cost_per_hour_usd=None)], [quota()])
    assert result["state"] == "blocked"


def test_runtime_must_fit_available_quota():
    result = plan_placement(job(max_runtime_minutes=600), [offer()], [quota(available_hours=1)])
    assert result["state"] == "blocked"


def test_runtime_limit_is_required():
    result = plan_placement(job(max_runtime_minutes=None), [offer()], [quota()])
    assert result["reason"] == "runtime_limit_required"


def test_minimum_resource_requirements_are_enforced():
    result = plan_placement(
        job(payload={"min_cpu_cores": 16}),
        [offer(cpu_cores=4)],
        [quota()],
    )
    assert result["state"] == "blocked"
