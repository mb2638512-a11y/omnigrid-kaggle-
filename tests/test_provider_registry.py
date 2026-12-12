import json
from pathlib import Path


def test_provider_catalog_has_unique_ids_and_sources():
    path = Path(__file__).parents[1] / "config" / "providers.json"
    catalog = json.loads(path.read_text(encoding="utf-8"))
    providers = catalog["providers"]
    ids = [provider["id"] for provider in providers]
    assert len(ids) == len(set(ids))
    assert len(providers) >= 10
    assert all(provider.get("source", "").startswith("https://") for provider in providers)
    assert all(provider.get("adapter_status") for provider in providers)


def test_provider_policy_never_promises_unlimited_external_quota():
    path = Path(__file__).parents[1] / "config" / "providers.json"
    catalog = json.loads(path.read_text(encoding="utf-8"))
    policy = catalog["policy"]
    assert policy["provider_quotas"] == "never_bypassed"
    assert policy["unknown_quota"] == "unknown_not_unlimited"
    assert policy["paid_compute"] == "explicit_opt_in_and_hard_budget"
