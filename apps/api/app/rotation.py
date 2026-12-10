"""Provider-neutral warm-standby cutover policy.

This module makes decisions only. It does not start Kaggle kernels or route traffic.
Those actions require a verified provider execution API and a durable scheduler.
"""
from typing import Literal

Action = Literal["wait", "prepare_standby", "cutover", "keep_old_worker", "blocked"]

def choose_rotation_action(
    *,
    minutes_remaining: float,
    standby_ready: bool,
    quota_available: bool,
    checkpoint_available: bool,
    new_worker_healthy: bool = False,
    traffic_switched: bool = False,
    prewarm_minutes: int = 45,
) -> dict[str, str]:
    """Return a safe next step; never retire the old worker before verified cutover."""
    if minutes_remaining > prewarm_minutes:
        return {"action": "wait", "reason": "Outside the configured prewarm window."}
    if not quota_available:
        return {"action": "blocked", "reason": "Provider quota is unavailable; retain the current worker."}
    if not standby_ready:
        return {"action": "prepare_standby", "reason": "Start and initialize a standby before the current worker expires."}
    if not checkpoint_available:
        return {"action": "keep_old_worker", "reason": "Workload state cannot be safely transferred; do not claim seamless rotation."}
    if not new_worker_healthy:
        return {"action": "keep_old_worker", "reason": "Standby has not passed its health check."}
    if not traffic_switched:
        return {"action": "cutover", "reason": "Standby is ready; switch traffic, then verify it before retiring the old worker."}
    return {"action": "keep_old_worker", "reason": "Keep the old worker during the post-cutover verification grace period."}
