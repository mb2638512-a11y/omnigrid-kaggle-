"""Vast.ai REST adapter for offer discovery and instance lifecycle.

Instance creation accepts an explicitly reviewed provider-native body. The adapter
does not invent pricing; caller must supply a live offer quote and a spend ceiling.
"""
from __future__ import annotations

import asyncio
import json
from datetime import datetime, timezone
from typing import Any

import httpx

from .base import (
    CapacityOffer, ExecutionRef, ExecutionStatus, QuotaConfidence,
    QuotaSnapshot, ResourceKind, WorkloadRequest,
)


class VastAIProvider:
    name = "vast_ai"

    def __init__(self, api_key: str, client: httpx.AsyncClient | None = None,
                 base_url: str = "https://cloud.vast.ai", sdk: Any = None):
        if not api_key:
            raise ValueError("A user-authorized Vast.ai API key is required.")
        self.api_key = api_key
        self._sdk = sdk
        self.client = client or httpx.AsyncClient(
            base_url=base_url.rstrip("/"),
            headers={"Authorization": f"Bearer {api_key}", "Accept": "application/json"},
            timeout=httpx.Timeout(30.0, connect=10.0),
        )
        self._owns_client = client is None

    async def close(self):
        if self._owns_client:
            await self.client.aclose()

    def _sdk_client(self):
        if self._sdk is None:
            try:
                from vastai import VastAI
            except ImportError as exc:
                raise RuntimeError("Install vastai to enable start/stop instance controls.") from exc
            self._sdk = VastAI(api_key=self.api_key)
        return self._sdk

    async def start_instance(self, instance_id: str, *,
                             paid_compute_approved: bool = False,
                             estimated_total_usd: float | None = None,
                             max_cost_usd: float | None = None):
        if paid_compute_approved is not True:
            raise PermissionError("Explicit paid-compute approval is required to start a Vast.ai instance.")
        if estimated_total_usd is None or max_cost_usd is None or max_cost_usd <= 0:
            raise ValueError("A live cost estimate and positive max_cost_usd ceiling are required.")
        if float(estimated_total_usd) < 0 or float(estimated_total_usd) > max_cost_usd:
            raise ValueError("Estimated Vast.ai spend exceeds the approved budget.")
        return await asyncio.to_thread(
            self._sdk_client().start_instance, id=int(instance_id)
        )

    async def stop_instance(self, instance_id: str):
        return await __import__("asyncio").to_thread(
            self._sdk_client().stop_instance, id=int(instance_id)
        )

    async def _request(self, method: str, path: str, **kwargs):
        response = await self.client.request(method, path, **kwargs)
        if response.status_code >= 400:
            raise RuntimeError(f"Vast.ai API {response.status_code}: {response.text[:1200]}")
        if response.status_code == 204 or not response.content:
            return {}
        return response.json()

    async def capabilities(self):
        return {
            "api_version": "api-v0",
            "offer_search": True, "instance_create": True, "instance_list": True,
            "instance_update": True, "instance_destroy": True,
            "billing": "account endpoints available; spend/credit parsing not enabled",
            "hardware_catalog": "live marketplace offers",
            "quota": "no universal remaining GPU-hour quota; live offers and account billing are separate",
        }

    async def search_offers(self, query: dict[str, Any], limit: int = 50):
        if not isinstance(query, dict) or not query:
            raise ValueError("A non-empty Vast.ai offer query is required.")
        if not 1 <= limit <= 500:
            raise ValueError("limit must be between 1 and 500.")
        encoded = json.dumps(query, separators=(",", ":"))
        return await self._request("GET", "/api/v0/bundles/", params={"q": encoded, "limit": limit})

    async def list_instances(self):
        return await self._request("GET", "/api/v0/instances/")

    async def update_instance(self, instance_id: str, changes: dict[str, Any], *,
                              paid_compute_approved: bool = False,
                              estimated_total_usd: float | None = None,
                              max_cost_usd: float | None = None):
        if paid_compute_approved is not True:
            raise PermissionError("Explicit paid-compute approval is required.")
        if estimated_total_usd is None or max_cost_usd is None or max_cost_usd <= 0:
            raise ValueError("A live cost estimate and positive max_cost_usd ceiling are required.")
        if float(estimated_total_usd) < 0 or float(estimated_total_usd) > max_cost_usd:
            raise ValueError("Estimated spend exceeds the approved max_cost_usd ceiling.")
        if not isinstance(changes, dict) or not changes:
            raise ValueError("Instance changes must be a non-empty object.")
        return await self._request("PUT", f"/api/v0/instances/{instance_id}/", json=changes)

    async def destroy_instance(self, instance_id: str, confirmed: bool = False):
        if not confirmed:
            raise PermissionError("Destroying a Vast.ai instance requires explicit confirmation.")
        return await self._request("DELETE", f"/api/v0/instances/{instance_id}/")

    async def discover_offers(self, query: dict[str, Any], limit: int = 50):
        result = await self.search_offers(query, limit=limit)
        rows = result.get("offers", result.get("bundles", []))
        offers = []
        for row in rows:
            gpu_count = int(row.get("num_gpus") or 0)
            gpu_name = row.get("gpu_name") or row.get("gpu_name_display")
            price = row.get("dph_total")
            region = row.get("geolocation") or row.get("geolocation_display")
            offers.append(CapacityOffer(
                provider=self.name,
                resource=ResourceKind.GPU if gpu_count else ResourceKind.CPU,
                accelerator=str(gpu_name) if gpu_name else None,
                cpu_cores=float(row["cpu_cores"]) if row.get("cpu_cores") is not None else None,
                memory_gib=float(row["cpu_ram"]) if row.get("cpu_ram") is not None else None,
                accelerator_memory_gib=(float(row["gpu_ram"]) / 1024.0) if row.get("gpu_ram") is not None else None,
                region=str(region) if region else None,
                available=bool(row.get("rentable", False)),
                observed_at=datetime.now(timezone.utc),
                limitations=tuple(
                    f"{key}:{row[key]}" for key in ("reliability", "verified", "interruptible")
                    if key in row
                ),
                cost_per_hour_usd=float(price) if price is not None else None,
            ))
        return offers

    async def discover_capacity(self):
        # Offer search requires workload-specific filters; don't query an unbounded marketplace.
        return []

    async def read_quota(self, resource: ResourceKind):
        return QuotaSnapshot(
            provider=self.name, account_ref="connected-vast-account",
            resource=resource, limit_hours=None, consumed_hours=None,
            available_hours=None, window_resets_at=None,
            observed_at=datetime.now(timezone.utc), confidence=QuotaConfidence.UNKNOWN,
            source="Vast.ai is a live marketplace; no universal GPU-hour quota is inferred.",
        )

    async def submit(self, workload: WorkloadRequest):
        payload = dict(workload.payload or {})
        if payload.pop("paid_compute_approved", False) is not True:
            raise PermissionError("Explicit paid-compute approval is required.")
        if workload.max_cost_usd is None or workload.max_cost_usd <= 0:
            raise ValueError("A positive max_cost_usd budget is required.")
        offer_id = payload.pop("offer_id", None)
        quote_total = payload.pop("quoted_total_usd", None)
        create_body = payload.pop("create_body", None)
        if offer_id is None or quote_total is None or float(quote_total) > workload.max_cost_usd:
            raise ValueError("A live offer_id and quoted_total_usd within budget are required.")
        if not isinstance(create_body, dict) or not create_body:
            raise ValueError("create_body must contain the reviewed Vast.ai instance request.")
        if payload:
            raise ValueError(f"Unknown Vast.ai submit options: {sorted(payload)}")
        result = await self._request("PUT", f"/api/v0/asks/{offer_id}/", json=create_body)
        instance_id = result.get("new_contract") or result.get("id") or result.get("instance_id")
        if not instance_id:
            raise RuntimeError("Vast.ai response did not contain a created instance identifier.")
        return ExecutionRef(
            provider=self.name, execution_id=str(instance_id),
            submitted_at=datetime.now(timezone.utc),
            metadata={"offer_id": str(offer_id), "quoted_total_usd": float(quote_total)},
        )

    async def get_status(self, execution_id: str):
        rows = await self.list_instances()
        instances = rows.get("instances", rows if isinstance(rows, list) else [])
        item = next((x for x in instances if str(x.get("id")) == str(execution_id)), None)
        if item is None:
            return ExecutionStatus(execution_id=execution_id, state="unknown",
                                   message="Instance not present in current account listing.")
        return ExecutionStatus(execution_id=execution_id,
                               state=str(item.get("actual_status") or item.get("cur_state") or "unknown").lower(),
                               message=item.get("status_msg"))

    async def get_logs(self, execution_id: str):
        raise NotImplementedError("Vast.ai instance logs are accessed through the instance connection/SSH surface.")

    async def cancel(self, execution_id: str):
        # Vast's official Python SDK maps stop_instance to the provider's reversible stop action.
        await self.stop_instance(execution_id)
        return True

    async def collect_outputs(self, execution_id: str):
        return []
