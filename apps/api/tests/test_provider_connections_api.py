from datetime import datetime, timezone

from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

import app.providers_routes as provider_routes
from app.config import settings
from app.db import _engines
from app.main import app
from app.providers.base import QuotaConfidence, QuotaSnapshot, ResourceKind


class FakeProvider:
    async def capabilities(self):
        return {"jobs": ["submit", "status"]}

    async def discover_capacity(self):
        return []

    async def read_quota(self, resource):
        return QuotaSnapshot(
            provider="kaggle", account_ref="test-account", resource=resource,
            limit_hours=None, consumed_hours=None, available_hours=None,
            window_resets_at=None, observed_at=datetime.now(timezone.utc),
            confidence=QuotaConfidence.UNKNOWN, source="fake diagnostic",
        )

    async def close(self):
        return None


def test_provider_connection_secrets_are_encrypted_and_never_returned(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "credential_encryption_key", Fernet.generate_key().decode("ascii"))
    monkeypatch.setattr(settings, "database_url", None)
    monkeypatch.setattr(settings, "database_path", str(tmp_path / "provider-vault.sqlite3"))
    _engines.clear()

    def create_adapter(provider_id, credentials):
        assert provider_id == "kaggle"
        assert credentials["api_token"] == "super-secret-token"
        return FakeProvider()

    async def probe(provider_id, adapter):
        return {"valid": True, "read_only": True}

    monkeypatch.setattr(provider_routes.registry, "create", create_adapter)
    monkeypatch.setattr(provider_routes, "_probe", probe)

    with TestClient(app) as client:
        created = client.post("/api/v1/providers/kaggle/connections", json={
            "account_label": "Mustafa Kaggle",
            "credentials": {"api_token": "super-secret-token", "username": "mustafa"},
        })
        assert created.status_code == 201
        connection = created.json()["connection"]
        connection_id = connection["id"]
        assert "credentials_ciphertext" not in connection
        assert "super-secret-token" not in created.text

        listed = client.get("/api/v1/providers/kaggle/connections")
        assert listed.status_code == 200
        assert "super-secret-token" not in listed.text

        tested = client.post(f"/api/v1/providers/kaggle/connections/{connection_id}/test")
        assert tested.status_code == 200
        assert tested.json()["connection"]["status"] == "connected"
        assert "super-secret-token" not in tested.text

        quota = client.get(
            f"/api/v1/providers/kaggle/connections/{connection_id}/quota?resource=gpu"
        )
        assert quota.status_code == 200
        assert quota.json()["confidence"] == "unknown"

        revoked = client.delete(f"/api/v1/providers/kaggle/connections/{connection_id}")
        assert revoked.status_code == 204
        assert client.get("/api/v1/providers/kaggle/connections").json()["items"] == []
