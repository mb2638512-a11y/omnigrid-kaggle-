"""Google Colab MCP adapter.

Uses the official Colab MCP endpoint and user-authorized Google OAuth access token.
Runtime creation is quota-limited; the adapter intentionally reuses runtimes and
does not treat a timed-out MCP execution as a failed remote execution.
"""
from __future__ import annotations

import base64
import json
import posixpath
import re
import uuid
from urllib.parse import quote
from datetime import datetime, timezone
from typing import Any

import httpx

from .base import (
    CapacityOffer, ExecutionRef, ExecutionStatus, QuotaConfidence,
    QuotaSnapshot, ResourceKind, WorkloadRequest,
)


class ColabMCPError(RuntimeError):
    def __init__(self, code: Any, message: str):
        self.code = str(code)
        self.message = message
        self.retryable = self.code in {"RESOURCE_EXHAUSTED", "UNAVAILABLE", "DEADLINE_EXCEEDED"}
        super().__init__(f"Colab MCP {self.code}: {message}")


class ColabMCPProvider:
    name = "google_colab"

    def __init__(self, access_token: str, client: httpx.AsyncClient | None = None,
                 endpoint: str = "https://colaboratory.googleapis.com/mcp"):
        if not access_token:
            raise ValueError("A user-authorized Google OAuth access token is required.")
        self.access_token = access_token
        self.endpoint = endpoint
        self.client = client or httpx.AsyncClient(
            headers={
                "Authorization": f"Bearer {access_token}",
                "Content-Type": "application/json",
                "Accept": "application/json, text/event-stream",
            },
            timeout=httpx.Timeout(630.0, connect=15.0),
        )
        self._owns_client = client is None
        self._owned_runtimes: set[str] = set()
        self._owned_sessions: set[str] = set()

    async def close(self):
        if self._owns_client:
            await self.client.aclose()

    async def call_tool(self, name: str, arguments: dict[str, Any] | None = None):
        response = await self.client.post(self.endpoint, json={
            "jsonrpc": "2.0",
            "id": str(uuid.uuid4()),
            "method": "tools/call",
            "params": {"name": name, "arguments": arguments or {}},
        })
        if response.status_code >= 400:
            raise RuntimeError(f"Colab MCP HTTP {response.status_code}: {response.text[:1200]}")
        content_type = response.headers.get("content-type", "")
        if "text/event-stream" in content_type:
            body = None
            for line in response.text.splitlines():
                if line.startswith("data:"):
                    candidate = line[5:].strip()
                    if candidate:
                        body = __import__("json").loads(candidate)
            if body is None:
                raise RuntimeError("Colab MCP returned an empty event stream.")
        else:
            body = response.json()
        if body.get("error"):
            error = body["error"]
            raise ColabMCPError(error.get("code"), error.get("message", "MCP tool error"))
        result = body.get("result") or {}
        if result.get("isError"):
            raise RuntimeError(str(result.get("content", "Colab MCP tool failed"))[:1200])
        if "structuredContent" in result:
            return result["structuredContent"]
        content = result.get("content", [])
        parsed = []
        for item in content:
            if item.get("type") == "text":
                parsed.append(item.get("text", ""))
        return {"content": parsed}

    async def list_runtime_specs(self):
        return await self.call_tool("list_runtime_specs", {})

    async def list_runtimes(self):
        return await self.call_tool("list_runtimes", {})

    async def create_runtime(self, runtime_spec: dict[str, Any], runtime_id: str | None = None,
                            request_id: str | None = None):
        if not isinstance(runtime_spec, dict) or not runtime_spec:
            raise ValueError("An eligible runtimeSpec from list_runtime_specs is required.")
        available = await self.list_runtime_specs()
        eligible = [
            item.get("key") for item in available.get("runtimeSpecs", [])
            if item.get("eligible") is True
        ]
        if runtime_spec not in eligible:
            raise ValueError("Requested Colab runtime spec is not currently eligible for this account.")
        stable_request_id = (
            str(uuid.uuid5(
                uuid.NAMESPACE_URL,
                request_id + ":" + json.dumps(runtime_spec, sort_keys=True, separators=(",", ":")),
            ))
            if request_id else str(uuid.uuid4())
        )
        args = {
            "runtime": {"runtimeSpec": runtime_spec},
            "requestId": stable_request_id,
        }
        if runtime_id:
            args["runtimeId"] = runtime_id
        result = await self.call_tool("create_runtime", args)
        name = result.get("name") or result.get("runtime", {}).get("name")
        if name:
            self._owned_runtimes.add(name)
        return result

    async def create_session(self, runtime_name: str, session_name: str):
        if not isinstance(session_name, str) or not re.fullmatch(r"[a-z][a-z0-9-]{0,62}", session_name):
            raise ValueError("A stable sessionId (1-63 lowercase letters, digits or hyphens) is required for safe retries.")
        args = {"parent": runtime_name, "sessionId": session_name}
        result = await self.call_tool("create_session", args)
        name = result.get("name")
        if name:
            self._owned_sessions.add(name)
        return result

    async def get_runtime(self, runtime_name: str):
        return await self.call_tool("get_runtime", {"name": runtime_name})

    async def get_subscription(self):
        return await self.call_tool("get_subscription", {})

    async def list_sessions(self, runtime_name: str):
        return await self.call_tool("list_sessions", {"parent": runtime_name})

    @staticmethod
    def _safe_runtime_path(path: str) -> str:
        normalized = posixpath.normpath(path).lstrip("/")
        if not normalized or normalized == "." or normalized.startswith("../") or normalized == "..":
            raise ValueError("Runtime file path must stay inside the runtime filesystem.")
        return normalized

    async def upload_file(self, runtime_name: str, path: str, content: bytes,
                          text: bool = False):
        if len(content) > 50 * 1024 * 1024:
            if text:
                raise ValueError("Chunked upload currently accepts binary bytes; encode text as UTF-8 bytes.")
            return await self.upload_file_chunked(runtime_name, path, content)
        runtime = await self.get_runtime(runtime_name)
        info = runtime.get("connectionInfo") or {}
        url, token = info.get("url"), info.get("token")
        if not url or not token:
            raise RuntimeError("Colab runtime connectionInfo is missing or expired.")
        safe_path = self._safe_runtime_path(path)
        parent = posixpath.dirname(safe_path)
        if parent:
            await self.create_directory(runtime_name, parent)
        body = {
            "type": "file",
            "format": "text" if text else "base64",
            "content": content.decode("utf-8") if text else base64.b64encode(content).decode("ascii"),
        }
        response = await self.client.put(
            f"{url.rstrip('/')}/api/contents/{quote(safe_path, safe='/')}",
            headers={"X-Colab-Runtime-Proxy-Token": token},
            json=body,
        )
        if response.status_code >= 400:
            raise RuntimeError(f"Colab runtime upload HTTP {response.status_code}: {response.text[:1000]}")
        return response.json()

    async def create_directory(self, runtime_name: str, path: str):
        runtime = await self.get_runtime(runtime_name)
        info = runtime.get("connectionInfo") or {}
        url, token = info.get("url"), info.get("token")
        if not url or not token:
            raise RuntimeError("Colab runtime connectionInfo is missing or expired.")
        safe_path = self._safe_runtime_path(path)
        current = ""
        result = {}
        for part in safe_path.split("/"):
            current = f"{current}/{part}".lstrip("/")
            response = await self.client.put(
                f"{url.rstrip('/')}/api/contents/{quote(current, safe='/')}",
                headers={"X-Colab-Runtime-Proxy-Token": token},
                json={"type": "directory"},
            )
            if response.status_code >= 400 and response.status_code != 409:
                raise RuntimeError(f"Colab directory create HTTP {response.status_code}: {response.text[:1000]}")
            result = response.json() if response.status_code != 409 and response.content else {}
        return result

    async def upload_file_chunked(self, runtime_name: str, path: str, content: bytes):
        runtime = await self.get_runtime(runtime_name)
        info = runtime.get("connectionInfo") or {}
        url, token = info.get("url"), info.get("token")
        if not url or not token:
            raise RuntimeError("Colab runtime connectionInfo is missing or expired.")
        safe_path = self._safe_runtime_path(path)
        parent = posixpath.dirname(safe_path)
        if parent:
            await self.create_directory(runtime_name, parent)
        chunk_size = 36 * 1024 * 1024
        chunks = [content[i:i + chunk_size] for i in range(0, len(content), chunk_size)]
        if not chunks:
            chunks = [b""]
        result = None
        for index, chunk in enumerate(chunks, start=1):
            chunk_number = -1 if index == len(chunks) else index
            response = await self.client.put(
                f"{url.rstrip('/')}/api/contents/{quote(safe_path, safe='/')}",
                headers={"X-Colab-Runtime-Proxy-Token": token},
                json={
                    "type": "file", "format": "base64",
                    "content": base64.b64encode(chunk).decode("ascii"),
                    "chunk": chunk_number,
                },
            )
            if response.status_code >= 400:
                raise RuntimeError(f"Colab chunk upload HTTP {response.status_code}: {response.text[:1000]}")
            result = response.json()
        return result

    async def download_file(self, runtime_name: str, path: str,
                            byte_range: str | None = None):
        runtime = await self.get_runtime(runtime_name)
        info = runtime.get("connectionInfo") or {}
        url, token = info.get("url"), info.get("token")
        if not url or not token:
            raise RuntimeError("Colab runtime connectionInfo is missing or expired.")
        safe_path = self._safe_runtime_path(path)
        headers = {"X-Colab-Runtime-Proxy-Token": token}
        if byte_range:
            headers["Range"] = byte_range
        response = await self.client.get(
            f"{url.rstrip('/')}/files/{quote(safe_path, safe='/')}", headers
        )
        if response.status_code >= 400:
            raise RuntimeError(f"Colab runtime download HTTP {response.status_code}: {response.text[:1000]}")
        return response.content

    async def execute_code(self, code: str, session: str | None = None,
                           runtime: str | None = None, execution_id: str | None = None):
        if bool(session) == bool(runtime):
            raise ValueError("Set exactly one of session or runtime.")
        if not isinstance(code, str) or not code.strip():
            raise ValueError("code must be non-empty.")
        args = {"code": code}
        if session:
            if not execution_id:
                raise ValueError("A new UUID execution_id is required for session calls so timeouts can be reattached safely.")
            try:
                uuid.UUID(execution_id)
            except ValueError as exc:
                raise ValueError("execution_id must be a UUID.") from exc
            args["session"] = session
            args["executionId"] = execution_id
        else:
            if execution_id:
                raise ValueError("Colab runtime-target executions cannot be reattached; use a session target for resumable calls.")
            args["runtime"] = runtime
        return await self.call_tool("execute_code", args)

    async def delete_session(self, session_name: str):
        if session_name not in self._owned_sessions:
            raise PermissionError("OMNIGRID may close only Colab sessions it created.")
        result = await self.call_tool("delete_session", {"name": session_name})
        self._owned_sessions.discard(session_name)
        return result

    async def delete_runtime(self, runtime_name: str, confirmed: bool = False,
                             user_requested: bool = False):
        if not confirmed:
            raise PermissionError("Deleting a Colab runtime deletes its files and sessions; explicit confirmation required.")
        if runtime_name not in self._owned_runtimes and not user_requested:
            raise PermissionError("OMNIGRID may delete only runtimes it created unless the user explicitly requests deletion.")
        result = await self.call_tool("delete_runtime", {"name": runtime_name})
        self._owned_runtimes.discard(runtime_name)
        return result

    async def capabilities(self):
        return {
            "api": "official_google_colab_mcp",
            "runtime_specs": True, "list_runtimes": True, "create_runtime": True,
            "get_runtime": True, "delete_runtime": True, "create_session": True,
            "list_sessions": True, "delete_session": True, "execute_code": True,
            "runtime_file_transfer": "upload/download via get_runtime connectionInfo; single upload max 50MB; sequential chunked uploads supported",
            "execution_resume": "session calls require a UUID executionId; reuse the identical session and executionId after DEADLINE_EXCEEDED/UNAVAILABLE",
            "quota": "runtime creation and accelerator availability are provider controlled",
            "persistent_storage": "runtime files are ephemeral; external storage/checkpoints required",
        }

    async def discover_capacity(self):
        result = await self.list_runtime_specs()
        specs = result.get("runtimeSpecs", [])
        offers = []
        for item in specs:
            key = item.get("key", {})
            if not item.get("eligible", False):
                continue
            variant = str(key.get("variant", "VARIANT_CPU"))
            accelerator = key.get("accelerator")
            shape = key.get("shape")
            resource = (
                ResourceKind.TPU if "TPU" in variant
                else ResourceKind.GPU if "GPU" in variant
                else ResourceKind.CPU
            )
            offers.append(CapacityOffer(
                provider=self.name, resource=resource,
                accelerator=accelerator if accelerator and accelerator != "NONE" else None,
                cpu_cores=None, memory_gib=None, accelerator_memory_gib=None,
                region=None, available=True, observed_at=datetime.now(timezone.utc),
                limitations=(f"shape:{shape}", "quota_and_capacity_are_dynamic"),
                cost_per_hour_usd=None,
            ))
        return offers

    async def read_quota(self, resource: ResourceKind):
        return QuotaSnapshot(
            provider=self.name, account_ref="connected-google-account",
            resource=resource, limit_hours=None, consumed_hours=None,
            available_hours=None, window_resets_at=None,
            observed_at=datetime.now(timezone.utc), confidence=QuotaConfidence.UNKNOWN,
            source="Colab MCP does not provide a universal remaining compute-unit/GPU-hour quota snapshot.",
        )

    async def submit(self, workload: WorkloadRequest):
        payload = dict(workload.payload or {})
        runtime_spec = payload.pop("runtime_spec", None)
        if payload:
            raise ValueError(f"Unknown Colab runtime options: {sorted(payload)}")
        runtime = await self.create_runtime(
            runtime_spec, request_id=workload.idempotency_key or workload.job_id
        )
        name = runtime.get("name") or runtime.get("runtime", {}).get("name")
        if not name:
            raise RuntimeError("Colab create_runtime response did not include runtime.name.")
        return ExecutionRef(
            provider=self.name, execution_id=str(name),
            submitted_at=datetime.now(timezone.utc),
            metadata={"runtime": runtime},
        )

    async def get_status(self, execution_id: str):
        result = await self.list_runtimes()
        rows = result.get("runtimes", result if isinstance(result, list) else [])
        item = next((row for row in rows if row.get("name") == execution_id), None)
        if item is None:
            return ExecutionStatus(execution_id=execution_id, state="unknown",
                                   message="Runtime not found in current Colab account listing.")
        return ExecutionStatus(execution_id=execution_id,
                               state=str(item.get("state") or item.get("status") or "unknown").lower())

    async def get_logs(self, execution_id: str):
        raise NotImplementedError("Colab MCP returns execution stdout/stderr directly; it does not expose a generic runtime log stream.")

    async def cancel(self, execution_id: str):
        # Runtime deletion destroys its files and sessions; never map generic cancel to delete.
        return False

    async def collect_outputs(self, execution_id: str):
        return []
