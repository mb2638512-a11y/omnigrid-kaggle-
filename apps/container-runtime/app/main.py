from __future__ import annotations

import hmac
import os
import re
from typing import Annotated

import docker
from docker.errors import APIError, DockerException, ImageNotFound, NotFound
from fastapi import Depends, FastAPI, Header, HTTPException, status
from pydantic import BaseModel, Field, field_validator

APP_NAME = "OMNIGRID Container Runtime"
NAME_RE = re.compile(r"^[a-z][a-z0-9-]{1,38}$")
IMAGE_ALLOWLIST = {
    "python": os.getenv("IMAGE_PYTHON", "python:3.12-alpine"),
    "nginx": os.getenv("IMAGE_NGINX", "nginx:1.27-alpine"),
}
RUNTIME_NETWORK = os.getenv("RUNTIME_NETWORK", "omnigrid-workloads")
API_TOKEN = os.getenv("OMNIGRID_RUNTIME_TOKEN", "")
DOCKER_BASE_URL = os.getenv("DOCKER_HOST")


def docker_client():
    if DOCKER_BASE_URL:
        return docker.DockerClient(base_url=DOCKER_BASE_URL, timeout=8)
    return docker.from_env(timeout=8)


def require_token(authorization: Annotated[str | None, Header()] = None) -> None:
    if not API_TOKEN:
        raise HTTPException(status_code=503, detail="Container runtime is not configured")
    expected = f"Bearer {API_TOKEN}"
    if not authorization or not hmac.compare_digest(authorization, expected):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid runtime credentials")


class CreateContainer(BaseModel):
    name: str = Field(min_length=2, max_length=40)
    template: str
    command: list[str] = Field(default_factory=list, max_length=16)
    memory_mb: int = Field(default=256, ge=64, le=1024)
    cpu_limit: float = Field(default=0.5, gt=0, le=2)

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str) -> str:
        if not NAME_RE.fullmatch(value):
            raise ValueError("name must be lowercase letters, digits, and hyphens")
        return value

    @field_validator("command")
    @classmethod
    def validate_command(cls, value: list[str]) -> list[str]:
        if any(not part or len(part) > 256 for part in value):
            raise ValueError("command entries must be non-empty and at most 256 characters")
        return value


app = FastAPI(title=APP_NAME, version="0.1.0", docs_url=None, redoc_url=None)


@app.get("/health")
def health():
    return {"status": "ok", "service": "container-runtime", "configured": bool(API_TOKEN)}


@app.get("/v1/runtime")
def runtime_status(_: None = Depends(require_token)):
    try:
        client = docker_client()
        info = client.version()
        return {"connected": True, "engine_version": info.get("Version"), "api_version": info.get("ApiVersion")}
    except DockerException as exc:
        raise HTTPException(status_code=503, detail="Docker engine unavailable") from exc


@app.get("/v1/containers")
def list_containers(_: None = Depends(require_token)):
    try:
        client = docker_client()
        items = client.containers.list(all=True, filters={"label": "io.omnigrid.managed=true"})
        return {"items": [
            {"id": c.short_id, "name": c.name, "status": c.status,
             "image": c.image.tags[0] if c.image.tags else c.image.short_id}
            for c in items
        ]}
    except DockerException as exc:
        raise HTTPException(status_code=503, detail="Docker engine unavailable") from exc


@app.post("/v1/containers", status_code=201)
def create_container(payload: CreateContainer, _: None = Depends(require_token)):
    image = IMAGE_ALLOWLIST.get(payload.template)
    if not image:
        raise HTTPException(status_code=400, detail="Unknown container template")
    client = docker_client()
    name = f"og-{payload.name}"
    try:
        client.images.get(image)
    except ImageNotFound:
        try:
            client.images.pull(image)
        except DockerException as exc:
            raise HTTPException(status_code=502, detail="Approved image could not be fetched") from exc
    try:
        container = client.containers.create(
            image=image,
            name=name,
            command=payload.command or ["sh", "-c", "while true; do sleep 3600; done"],
            detach=True,
            network=RUNTIME_NETWORK,
            mem_limit=f"{payload.memory_mb}m",
            nano_cpus=int(payload.cpu_limit * 1_000_000_000),
            pids_limit=128,
            read_only=True,
            security_opt=["no-new-privileges:true"],
            cap_drop=["ALL"],
            privileged=False,
            init=True,
            tmpfs={"/tmp": "rw,noexec,nosuid,size=16m", "/var/cache/nginx": "rw,noexec,nosuid,size=32m", "/var/run": "rw,noexec,nosuid,size=8m"},
            labels={"io.omnigrid.managed": "true", "io.omnigrid.template": payload.template},
        )
        container.start()
        container.reload()
        return {"id": container.short_id, "name": container.name, "status": container.status, "template": payload.template}
    except APIError as exc:
        raise HTTPException(status_code=502, detail="Container could not be created") from exc


def managed_container(container_id: str):
    if not re.fullmatch(r"[a-fA-F0-9]{4,64}", container_id):
        raise HTTPException(status_code=400, detail="Invalid container id")
    try:
        container = docker_client().containers.get(container_id)
        if container.labels.get("io.omnigrid.managed") != "true":
            raise HTTPException(status_code=404, detail="Managed container not found")
        return container
    except NotFound as exc:
        raise HTTPException(status_code=404, detail="Container not found") from exc
    except DockerException as exc:
        raise HTTPException(status_code=503, detail="Docker engine unavailable") from exc


@app.post("/v1/containers/{container_id}/restart")
def restart_container(container_id: str, _: None = Depends(require_token)):
    container = managed_container(container_id)
    try:
        container.restart(timeout=5)
        container.reload()
        return {"id": container.short_id, "status": container.status}
    except APIError as exc:
        raise HTTPException(status_code=502, detail="Container restart failed") from exc


@app.post("/v1/containers/{container_id}/stop")
def stop_container(container_id: str, _: None = Depends(require_token)):
    container = managed_container(container_id)
    try:
        container.stop(timeout=5)
        container.reload()
        return {"id": container.short_id, "status": container.status}
    except APIError as exc:
        raise HTTPException(status_code=502, detail="Container stop failed") from exc


@app.delete("/v1/containers/{container_id}")
def delete_container(container_id: str, _: None = Depends(require_token)):
    container = managed_container(container_id)
    try:
        container.remove(force=False)
        return {"id": container_id, "deleted": True}
    except APIError as exc:
        raise HTTPException(status_code=409, detail="Stop the container before deleting it") from exc


@app.get("/v1/containers/{container_id}/logs")
def container_logs(container_id: str, tail: int = 100, _: None = Depends(require_token)):
    if tail < 1 or tail > 500:
        raise HTTPException(status_code=400, detail="tail must be between 1 and 500")
    container = managed_container(container_id)
    try:
        raw = container.logs(tail=tail, timestamps=True)
        return {"id": container.short_id, "logs": raw.decode("utf-8", errors="replace")}
    except APIError as exc:
        raise HTTPException(status_code=502, detail="Container logs unavailable") from exc
