# OMNIGRID Docker Runtime

## Purpose

The Docker runtime is a dedicated, internal control-plane service. It is separate from Kaggle: Kaggle remains an external, temporary compute provider. Docker workloads run only on a host where OMNIGRID's Docker runtime overlay is deliberately deployed.

## Components

- `compose.runtime.yml`: optional runtime overlay.
- `docker-socket-proxy`: the only service mounting the host Docker socket; API sections are allowlisted.
- `container-runtime`: non-root FastAPI service that talks to the proxy, enforces image/template and resource allowlists, and exposes a narrow internal API.
- `omnigrid-workloads`: isolated bridge network for managed workloads.

The AI operator must call an audited OMNIGRID API action, never the Docker socket, Docker TCP API, shell, or container exec. Do not publish the runtime API port publicly.

## Current API

- `GET /health`: liveness only.
- `GET /v1/runtime`: authenticated engine version check.
- `GET /v1/containers`: list OMNIGRID-labelled containers.
- `POST /v1/containers`: create/start an approved `python` or `nginx` template.
- `POST /v1/containers/{id}/restart`
- `POST /v1/containers/{id}/stop`
- `GET /v1/containers/{id}/logs?tail=100`
- `DELETE /v1/containers/{id}`: removes only a stopped managed container.

All control endpoints require `Authorization: Bearer <OMNIGRID_RUNTIME_TOKEN>`. The runtime API is not published to the host by Compose.

## Safety limits

- No arbitrary image names, host bind mounts, host networking, published ports, privileged mode, added Linux capabilities, Docker exec, or arbitrary daemon access.
- Memory is 64–1024 MiB; CPU is capped at 2 cores; PID count is capped at 128.
- Containers run read-only root filesystems with all capabilities dropped and no-new-privileges.
- The Docker socket proxy still represents a sensitive host boundary. Run it only on a dedicated, trusted Docker host, keep its network internal, and do not expose its TCP port.
- This is a single-host runtime foundation, not yet a production multi-tenant platform. Authentication must be integrated with OMNIGRID user identity and tenant authorization before exposing customer controls.

## Local setup

1. Install Docker Engine or Docker Desktop with Compose v2 on a Linux host.
2. Create a strong random token and put it in the root `.env` as `OMNIGRID_RUNTIME_TOKEN=...`. Never commit `.env`.
3. Validate configuration: `docker compose -f docker-compose.yml -f compose.runtime.yml config`.
4. Start the runtime: `docker compose -f docker-compose.yml -f compose.runtime.yml up -d --build`.
5. Verify `container-runtime` health in Compose logs. The runtime is internal; call it from another trusted service on the Compose network.
6. Run the policy tests: `cd apps/container-runtime && python -m pip install -r requirements.txt && pytest -q`.

The overlay does not change the existing default Compose stack. It is an explicit opt-in until the host, authentication, and isolation model have been reviewed.
