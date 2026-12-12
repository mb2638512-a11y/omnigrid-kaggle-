import pytest

from app.providers.huggingface import HuggingFaceJobsProvider
from app.providers.registry import build_default_registry, ProviderNotImplementedError


def test_default_registry_only_advertises_executable_adapters():
    registry = build_default_registry()
    assert {"aws_batch", "azure_ml", "kaggle", "lambda_cloud", "colab_enterprise", "docker", "local_pc", "ssh_vps", "vertex_ai", "paperspace", "google_colab", "huggingface_jobs", "runpod", "vast_ai", "modal", "oci"} <= set(registry.available())
    with pytest.raises(ProviderNotImplementedError):
        registry.create("lambda_cloud", {"token": "not-used"})


def test_registry_requires_vault_supplied_credentials():
    registry = build_default_registry()
    with pytest.raises(ValueError):
        registry.create("runpod", {})


@pytest.mark.parametrize(
    ("value", "expected"),
    [(30, 30), ("30s", 30), ("15m", 900), ("2h", 7200), ("1d", 86400)],
)
def test_huggingface_timeout_units(value, expected):
    assert HuggingFaceJobsProvider._seconds(value) == expected


def test_huggingface_timeout_rejects_invalid_values():
    with pytest.raises(ValueError):
        HuggingFaceJobsProvider._seconds("0h")
    with pytest.raises(ValueError):
        HuggingFaceJobsProvider._seconds("forever")
