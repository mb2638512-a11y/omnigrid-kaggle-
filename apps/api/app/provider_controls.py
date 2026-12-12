"""Normalized provider control models and native-extension contract."""
from __future__ import annotations
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

Operation = Literal[
    "discover", "quota", "estimate", "create", "start", "stop", "restart",
    "submit", "execute", "status", "logs", "metrics", "cancel", "terminate",
    "delete", "upload", "download", "checkpoint", "restore", "schedule",
    "autoscale", "billing", "native"
]

@dataclass
class ControlCapability:
    operation: Operation
    supported: bool
    description: str = ""
    destructive: bool = False
    requires_confirmation: bool = False

@dataclass
class NativeOption:
    name: str
    schema: dict[str, Any]
    description: str = ""
    required: bool = False

@dataclass
class ProviderControlSurface:
    provider_id: str
    capabilities: list[ControlCapability] = field(default_factory=list)
    native_options: list[NativeOption] = field(default_factory=list)
    api_version: str | None = None
    docs_url: str | None = None

class AdvancedComputeProvider(Protocol):
    async def discover_resources(self, filters: dict[str, Any]) -> list[dict[str, Any]]: ...
    async def get_control_surface(self) -> ProviderControlSurface: ...
    async def invoke_native(self, operation: str, arguments: dict[str, Any]) -> dict[str, Any]: ...

def require_native_allowlist(operation: str, allowed: set[str]) -> None:
    if operation not in allowed:
        raise ValueError(f"Unsupported native provider operation: {operation}")
