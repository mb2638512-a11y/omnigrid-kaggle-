# OMNIGRID Kaggle

A responsive, cross-device control plane for authorized compute workloads. Kaggle is the first provider target; the architecture is provider-neutral.

## Current implementation

- Responsive Next.js dashboard and FastAPI control plane.
- PostgreSQL + SQLite persistence with Alembic migrations.
- Idempotent job intake and atomic transactional outbox.
- Database-backed scheduler lease and outbox reconciliation worker.
- Worker registry with heartbeat, stale-worker detection, and graceful offline state.
- Read-only fail-closed placement preview and worker health endpoint.
- Kaggle CLI diagnostics, own-kernel listing/status/logs.
- CI for migrations, PostgreSQL persistence, worker safety, and web production build.

## Important current boundary

The background worker reconciles accepted jobs and keeps them queued when verified provider capacity is unavailable. **It does not launch Kaggle jobs.** Kaggle quota remains unknown and interactive session start/stop is not claimed. The API does not execute arbitrary workload payloads.

"24/7" describes the target availability of the control plane, not unlimited free Kaggle compute. Continuous compute needs authorized capacity with its own limits and costs.

## Local development

1. Copy `.env.example` to `.env`.
2. Set a strong local `POSTGRES_PASSWORD`.
3. Configure Kaggle credentials only on the API host.
4. Run `docker compose up --build`.
5. Open `http://localhost:3000`; API docs: `http://localhost:8000/docs`.

The Compose worker starts after the API is healthy and polls the durable outbox every 10 seconds. Worker liveness is available at `/api/v1/scheduler/workers`. Do not expose the current API publicly; multi-user authentication and tenant isolation are not complete.
