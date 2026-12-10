# Workload queue API

## Current scope

The API now accepts a workload *description* and persists it before acknowledging the request. It does not execute arbitrary user code and it does not dispatch to Kaggle yet.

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

SQLite is used for local development only. The job row is written before the API acknowledges it, and the database is stored in the configured persistent data volume. Production requires PostgreSQL, schema migrations, a transactional outbox/durable queue, and distributed scheduler leases.

## Deliberate limitations

- `dispatch_enabled` is false. No scheduler or provider execution worker is connected yet.
- `running`, `completed`, and `failed` are reserved states; the current queue API does not claim to transition jobs into them.
- The payload is bounded to 16 KiB and is metadata/artifact references, not executable shell or Python code.
- The idempotency key prevents duplicate intake, not duplicate execution. Dispatch must add an outbox, provider idempotency, and lease/lock handling.
- A temporary single bearer-token gate now protects all /api/v1 routes when OMNIGRID_ENV=production; the service fails closed if OMNIGRID_API_ACCESS_TOKEN is missing. This is not multi-user authentication, tenant isolation, OAuth, or a replacement for per-user authorization. Keep the API private until those controls are implemented.
- The current browser dashboard does not hold or send this server token. Production deployment therefore needs an authenticated web-to-API session/BFF integration before the dashboard can be used with production mode enabled.
- The cancellation endpoint only cancels queued jobs. Running execution cancellation will be added only when provider adapters support it.

## Next engineering milestone

Replace the SQLite development store with PostgreSQL and migrations; add a durable queue/outbox, authenticated tenant identity, and scheduler lease before enabling any provider dispatch.
