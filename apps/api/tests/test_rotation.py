from app.rotation import choose_rotation_action

def test_rotation_waits_until_prewarm_window():
    assert choose_rotation_action(minutes_remaining=70, standby_ready=False, quota_available=True,
        checkpoint_available=True)["action"] == "wait"

def test_rotation_prepares_standby_45_minutes_before_expiry():
    assert choose_rotation_action(minutes_remaining=45, standby_ready=False, quota_available=True,
        checkpoint_available=True)["action"] == "prepare_standby"

def test_rotation_never_claims_cutover_without_checkpoint():
    result = choose_rotation_action(minutes_remaining=30, standby_ready=True, quota_available=True,
        checkpoint_available=False, new_worker_healthy=True)
    assert result["action"] == "keep_old_worker"

def test_rotation_blocks_when_quota_is_unavailable():
    assert choose_rotation_action(minutes_remaining=30, standby_ready=False, quota_available=False,
        checkpoint_available=True)["action"] == "blocked"

def test_cutover_only_after_standby_health_check():
    result = choose_rotation_action(minutes_remaining=20, standby_ready=True, quota_available=True,
        checkpoint_available=True, new_worker_healthy=True)
    assert result["action"] == "cutover"

def test_old_worker_is_retained_after_traffic_switch_during_grace():
    result = choose_rotation_action(minutes_remaining=10, standby_ready=True, quota_available=True,
        checkpoint_available=True, new_worker_healthy=True, traffic_switched=True)
    assert result["action"] == "keep_old_worker"
