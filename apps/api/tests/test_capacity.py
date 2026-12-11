import pytest
from app.capacity import QuotaWindow, estimate_capacity, workers_required


def test_30_gpu_hours_cover_less_than_one_fifth_of_a_week():
    result = estimate_capacity(QuotaWindow("kaggle", "gpu", 30))
    assert result.coverage_percent == pytest.approx(17.857142857)
    assert result.equivalent_continuous_workers == pytest.approx(30 / 168)
    assert result.additional_hours_needed == 138
    assert result.status == "insufficient"


def test_unknown_quota_is_not_treated_as_unlimited_or_zero():
    result = estimate_capacity(QuotaWindow("kaggle", "cpu", None))
    assert result.status == "unknown"
    assert result.coverage_percent is None
    assert result.additional_hours_needed is None


def test_workers_required_is_only_capacity_pool_math():
    assert workers_required(168, 30) == 6


def test_rejects_invalid_hours():
    with pytest.raises(ValueError):
        estimate_capacity(QuotaWindow("kaggle", "gpu", 30), 0)
    with pytest.raises(ValueError):
        workers_required(168, 0)
