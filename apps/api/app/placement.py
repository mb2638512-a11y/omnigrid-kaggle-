"""Conservative, provider-neutral placement policy.

This module plans only. It never submits workloads or infers missing quota/cost.
"""
import math
from typing import Iterable

from .providers.base import CapacityOffer, QuotaSnapshot, QuotaConfidence


def _meets_minimum(capacity: float | None, minimum) -> bool:
    if minimum is None:
        return True
    try:
        required = float(minimum)
    except (TypeError, ValueError):
        return False
    return (
        math.isfinite(required)
        and required >= 0
        and capacity is not None
        and capacity >= required
    )


def plan_placement(job: dict, offers: Iterable[CapacityOffer],
                   quotas: Iterable[QuotaSnapshot]) -> dict:
    offers = list(offers)
    quotas = list(quotas)
    resource = job.get("resource")
    runtime = job.get("max_runtime_minutes")
    payload = job.get("payload") or {}

    if not offers:
        return {"state": "blocked", "reason": "no_verified_capacity",
                "message": "No provider has advertised a verified capacity offer."}
    if not isinstance(runtime, int) or runtime <= 0:
        return {"state": "blocked", "reason": "runtime_limit_required",
                "message": "A finite positive maximum runtime is required before placement."}

    matching_offers = [offer for offer in offers if offer.resource.value == resource]
    if not matching_offers:
        return {"state": "blocked", "reason": "resource_unavailable",
                "message": f"No provider offer supports the requested {resource} resource."}

    candidates = []
    for offer in matching_offers:
        if not offer.available:
            continue
        if not _meets_minimum(offer.cpu_cores, payload.get("min_cpu_cores")):
            continue
        if not _meets_minimum(offer.memory_gib, payload.get("min_memory_gib")):
            continue
        if not _meets_minimum(
            offer.accelerator_memory_gib, payload.get("min_accelerator_memory_gib")
        ):
            continue

        quota = next((q for q in quotas
                      if q.provider == offer.provider and q.resource.value == resource), None)
        if (quota is None or quota.confidence != QuotaConfidence.VERIFIED
                or quota.available_hours is None):
            continue
        requested_hours = runtime / 60
        if quota.available_hours < requested_hours:
            continue

        hourly_cost = offer.cost_per_hour_usd
        if hourly_cost is None:
            continue
        estimated_cost = hourly_cost * requested_hours
        max_cost = job.get("max_cost_usd")
        if max_cost is not None:
            try:
                max_cost = float(max_cost)
            except (TypeError, ValueError):
                continue
            if not math.isfinite(max_cost) or max_cost < 0 or estimated_cost > max_cost:
                continue
        if max_cost is None and estimated_cost > 0:
            continue

        candidates.append((estimated_cost, offer.provider, offer, quota))

    if not candidates:
        return {"state": "blocked", "reason": "no_safe_eligible_offer",
                "message": "No offer passed availability, resource, verified quota, runtime and cost checks."}

    estimated_cost, _, offer, quota = sorted(candidates, key=lambda item: (item[0], item[1]))[0]
    return {
        "state": "eligible_for_review",
        "reason": "verified_offer_found",
        "provider": offer.provider,
        "resource": resource,
        "accelerator": offer.accelerator,
        "estimated_cost_usd": round(estimated_cost, 6),
        "quota_available_hours": quota.available_hours,
        "message": "A verified offer matches. This is a preview only; no workload was submitted.",
    }
