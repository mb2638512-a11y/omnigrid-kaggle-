"""Provider connection and diagnostics API.

This is a single-installation admin vault protected by the existing API bearer
token. Do not expose it as a public multi-tenant endpoint until user/tenant
identity and authorization are added.
"""
import json
import re
from uuid import uuid4
from datetime import datetime, timezone
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, Field, field_validator

from .credentials import encrypt_credentials, decrypt_credentials
from .db import (
    audit, create_provider_connection, get_provider_connection,
    list_provider_connections, update_provider_connection_test,
    delete_provider_connection,
)
from .providers.base import ResourceKind
from .providers.registry import build_default_registry
from .routes import require_api_access


router = APIRouter(
    prefix="/api/v1/providers",
    tags=["providers"],
    dependencies=[Depends(require_api_access)],
)
registry = build_default_registry()


class ProviderConnectionRequest(BaseModel):
    account_label: str = Field(default="Default account", min_length=1, max_length=120)
    credentials: dict[str, Any]

    @field_validator("credentials")
    @classmethod
    def credentials_must_be_bounded(cls, value):
        if not isinstance(value, dict) or not value:
            raise ValueError("credentials must be a non-empty JSON object.")
        encoded = json.dumps(value, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        if len(encoded) > 16384:
            raise ValueError("credentials must be at most 16 KiB.")
        return value


async def _probe(provider_id: str, adapter: Any):
    """Read-only, provider-specific authentication/connection diagnostic."""
    if provider_id == "kaggle":
        return await adapter.validate_credentials()
    if provider_id == "google_colab":
        specs = await adapter.list_runtime_specs()
        subscription = await adapter.get_subscription()
        return {"runtime_specs": specs, "subscription": subscription}
    if provider_id == "colab_enterprise":
        return await adapter.list_runtime_templates(pageSize=1)
    if provider_id == "huggingface_jobs":
        return await adapter.discover_capacity()
    if provider_id == "runpod":
        return await adapter.list_pods()
    if provider_id == "vast_ai":
        return await adapter.list_instances()
    if provider_id == "modal":
        return await adapter.get_billing_rates()
    if provider_id == "aws_batch":
        return await adapter.list_job_queues()
    if provider_id == "azure_ml":
        return await adapter.list_jobs()
    if provider_id == "oci":
        return await adapter.list_jobs(limit=1)
    if provider_id == "vertex_ai":
        return await adapter.list_custom_jobs(pageSize=1)
    if provider_id == "lambda_cloud":
        return await adapter.list_instance_types()
    if provider_id == "paperspace":
        return await adapter.list_machines(limit=1)
    if provider_id in {"docker", "ssh_vps", "local_pc"}:
        return await adapter.discover_capacity()
    raise ValueError(f"No read-only connection probe is registered for {provider_id}.")


async def _close(adapter: Any):
    close = getattr(adapter, "close", None)
    if close:
        result = close()
        if hasattr(result, "__await__"):
            await result


def _safe_error(error: Exception) -> str:
    message = str(error)[:1000]
    message = re.sub(r"(?i)(bearer\\s+)[A-Za-z0-9._~+/-]+", r"\\1[REDACTED]", message)
    message = re.sub(r"(?i)((?:api[_-]?key|token|secret|password)\\s*[:=]\\s*)[^,;\\s]+", r"\\1[REDACTED]", message)
    return message[:500]


def _connection_or_404(provider_id: str, connection_id: str):
    row = get_provider_connection(connection_id)
    if row is None or row["provider_id"] != provider_id:
        raise HTTPException(404, "Provider connection not found.")
    return row


@router.get("")
async def list_providers():
    connections = list_provider_connections()
    by_provider: dict[str, list[dict[str, Any]]] = {}
    for connection in connections:
        by_provider.setdefault(connection["provider_id"], []).append(connection)
    return {
        "mode": "single_installation_admin_vault",
        "providers": [
            {
                "provider_id": provider_id,
                "registered": True,
                "connections": by_provider.get(provider_id, []),
            }
            for provider_id in registry.available()
        ],
        "warning": "Credentials are encrypted at rest, but this API uses the installation-wide bearer token. Do not expose as multi-tenant until per-user authorization is added.",
    }


@router.get("/{provider_id}/connections")
async def list_connections(provider_id: str):
    if provider_id not in registry.available():
        raise HTTPException(404, "Provider adapter is not registered.")
    return {"items": list_provider_connections(provider_id)}


@router.post("/{provider_id}/connections", status_code=201)
async def connect_provider(provider_id: str, request: ProviderConnectionRequest):
    if provider_id not in registry.available():
        raise HTTPException(404, "Provider adapter is not registered.")
    try:
        ciphertext = encrypt_credentials(request.credentials)
    except RuntimeError as exc:
        raise HTTPException(503, str(exc))
    connection_id = str(uuid4())
    now = datetime.now(timezone.utc).isoformat()
    connection = create_provider_connection({
        "id": connection_id,
        "provider_id": provider_id,
        "account_label": request.account_label,
        "credentials_ciphertext": ciphertext,
        "created_at": now,
    })
    audit("provider.connection.created", connection_id, {"provider_id": provider_id})
    return {
        "connection": connection,
        "message": "Credentials encrypted and stored. Run the read-only connection test before using this provider.",
    }


@router.post("/{provider_id}/connections/{connection_id}/test")
async def test_provider_connection(provider_id: str, connection_id: str):
    row = _connection_or_404(provider_id, connection_id)
    try:
        credentials = decrypt_credentials(row["credentials_ciphertext"])
        adapter = registry.create(provider_id, credentials)
    except (RuntimeError, KeyError, TypeError, ValueError) as exc:
        updated = update_provider_connection_test(connection_id, "error", error=_safe_error(exc))
        audit("provider.connection.test_failed", connection_id, {"provider_id": provider_id, "error_type": type(exc).__name__})
        raise HTTPException(422, f"Provider credentials could not initialize the adapter: {_safe_error(exc)}")
    try:
        diagnostic = await _probe(provider_id, adapter)
        capabilities = await adapter.capabilities()
        capacity = await adapter.discover_capacity()
        quotas = []
        for resource in (ResourceKind.CPU, ResourceKind.GPU, ResourceKind.TPU):
            try:
                snapshot = await adapter.read_quota(resource)
                quotas.append(jsonable_encoder(snapshot))
            except Exception as quota_error:
                quotas.append({
                    "provider": provider_id,
                    "resource": resource.value,
                    "confidence": "unknown",
                    "error": str(quota_error)[:300],
                })
        updated = update_provider_connection_test(
            connection_id, "connected",
            capabilities=jsonable_encoder(capabilities),
            quotas=jsonable_encoder(quotas),
            error=None,
        )
        audit("provider.connection.test_succeeded", connection_id, {
            "provider_id": provider_id, "capacity_offers": len(capacity),
        })
        return {
            "connection": updated,
            "diagnostic": jsonable_encoder(diagnostic),
            "capabilities": jsonable_encoder(capabilities),
            "capacity": jsonable_encoder(capacity),
            "quotas": jsonable_encoder(quotas),
        }
    except Exception as exc:
        update_provider_connection_test(connection_id, "error", error=str(exc)[:500])
        audit("provider.connection.test_failed", connection_id, {
            "provider_id": provider_id, "error_type": type(exc).__name__,
        })
        raise HTTPException(502, f"Provider connection test failed: {_safe_error(exc)}")
    finally:
        await _close(adapter)


@router.get("/{provider_id}/connections/{connection_id}/quota")
async def provider_quota(provider_id: str, connection_id: str,
                         resource: Literal["cpu", "gpu", "tpu"] = "gpu"):
    row = _connection_or_404(provider_id, connection_id)
    try:
        adapter = registry.create(provider_id, decrypt_credentials(row["credentials_ciphertext"]))
    except Exception as exc:
        raise HTTPException(422, f"Could not initialize provider adapter: {_safe_error(exc)}")
    try:
        snapshot = await adapter.read_quota(ResourceKind(resource))
        return jsonable_encoder(snapshot)
    except Exception as exc:
        raise HTTPException(502, f"Provider quota lookup failed: {_safe_error(exc)}")
    finally:
        await _close(adapter)


@router.get("/{provider_id}/connections/{connection_id}/capacity")
async def provider_capacity(provider_id: str, connection_id: str):
    row = _connection_or_404(provider_id, connection_id)
    try:
        adapter = registry.create(provider_id, decrypt_credentials(row["credentials_ciphertext"]))
    except Exception as exc:
        raise HTTPException(422, f"Could not initialize provider adapter: {str(exc)[:400]}")
    try:
        offers = await adapter.discover_capacity()
        return {"items": jsonable_encoder(offers), "observed_at": datetime.now(timezone.utc).isoformat()}
    except Exception as exc:
        raise HTTPException(502, f"Provider capacity lookup failed: {_safe_error(exc)}")
    finally:
        await _close(adapter)


@router.delete("/{provider_id}/connections/{connection_id}", status_code=204)
async def revoke_provider_connection(provider_id: str, connection_id: str):
    row = _connection_or_404(provider_id, connection_id)
    deleted = delete_provider_connection(connection_id)
    if not deleted:
        raise HTTPException(404, "Provider connection not found.")
    audit("provider.connection.revoked", connection_id, {"provider_id": provider_id})
    return None
