from datetime import datetime, timezone
import pytest
from app.providers.base import QuotaConfidence, QuotaSnapshot, ResourceKind


def test_unknown_quota_cannot_be_filled_with_guessed_numbers():
    with pytest.raises(ValueError):
        QuotaSnapshot("kaggle", "account", ResourceKind.GPU, 30, 0, 30,
            None, datetime.now(timezone.utc), QuotaConfidence.UNKNOWN, "not verified")


def test_verified_quota_snapshot_accepts_measured_values():
    snapshot = QuotaSnapshot("example", "account", ResourceKind.GPU, 30, 12, 18,
        None, datetime.now(timezone.utc), QuotaConfidence.VERIFIED, "provider API")
    assert snapshot.available_hours == 18


def test_negative_quota_values_are_rejected():
    with pytest.raises(ValueError):
        QuotaSnapshot("example", "account", ResourceKind.CPU, -1, 0, 0,
            None, datetime.now(timezone.utc), QuotaConfidence.VERIFIED, "provider API")
