# Workload queue API

## Current scope

The API accepts a workload *description* and persists it before acknowledging the request. It does not execute arbitrary user code and it does not dispatch to Kaggle yet.

Endpoints:
- `POST /api/v1/jobs` — accept a job with an `Idempotency-Key` header.
- `GET /api/v1/jobs` — list recent jobs and state counts.
- `GET /api/v1/jobs/{job_id}` — retrieve one job.
- `POST /api/v1/jobs/{job_id}/cancel` — cancel only while still queued.

Example request:

```http
POST /api/v1/jobs
Idempotency-Key: model-eval-2026-001
Content-Type: application/json
```

```json
{
  "name": "model-evaluation",
  "resource": "gpu",
  "payload": {"artifact_uri": "s3://your-bucket/model.tar"},
  "max_runtime_minutes": 90,
  "max_cost_usd": 2.5,
  "checkpoint_uri": "s3://your-bucket/checkpoints/eval/"
}
```

The API returns HTTP 202 and a `queued` job. Repeating the same request with the same idempotency key returns the original record. Reusing that key with different workload parameters returns HTTP 409.

## Persistence

The data layer uses SQLAlchemy and supports PostgreSQL via `DATABASE_URL` and SQLite via `DATABASE_PATH`. Docker Compose starts PostgreSQL 16 and configures the API to use it. Local unit tests continue to use isolated SQLite files.

An initial Alembic migration now creates the audit and jobs tables. The API Docker image applies `alembic upgrade head` before starting Uvicorn. CI smoke-tests SQLite migration and tests migrations plus persistence against PostgreSQL. Existing SQLite data is not automatically copied into PostgreSQL.

The insert is protected by a unique idempotency-key constraint and a conflict-safe database insert. This is safe for concurrent duplicate intake, but it does not guarantee exactly-once execution.

Still outstanding: transactional outbox, distributed scheduler leases, connection-pool tuning, backup/restore, and operational migration runbooks.

## Deliberate limitations

- `dispatch_enabled` is false. No scheduler or provider execution worker is connected yet.
- `running`, `completed`, and `failed` are reserved states; the current queue API does not claim to transition jobs into them.
- The payload is bounded to 16 KiB and is metadata/artifact references, not executable shell or Python code.
- The idempotency key prevents duplicate intake, not duplicate execution. Dispatch must add an outbox, provider idempotency, and lease/lock handling.
- A temporary single bearer-token gate protects all /api/v1 routes when `OMNIGRID_ENV=production`; the service fails closed if `OMNIGRID_API_ACCESS_TOKEN` is missing. This is not multi-user authentication, tenant isolation, OAuth, or a replacement for per-user authorization. Keep the API private until those controls are implemented.
- The current browser dashboard does not hold or send this server token. Production deployment therefore needs an authenticated web-to-API session/BFF integration before the dashboard can be used with production mode enabled.
- The cancellation endpoint only cancels queued jobs. Running execution cancellation will be added only when provider adapters support it.

## Next engineering milestone

Add an outbox/lease-backed scheduler. Only then implement provider dispatch, worker heartbeats, checkpoint lifecycle, and quota-aware placement.
