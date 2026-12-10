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

## Persistence and outbox

The data layer uses SQLAlchemy and supports PostgreSQL via `DATABASE_URL` and SQLite via `DATABASE_PATH`. Docker Compose starts PostgreSQL 16. Alembic revisions create audit/jobs (0001), then the transactional outbox and scheduler leases (0002).

Job insertion and its `job.accepted` outbox event happen in the same database transaction. This prevents the classic failure where a job is committed but its notification is lost. It does not guarantee exactly-once downstream processing; consumers must be idempotent.

Outbox worker primitives are implemented:
- `claim_outbox_events(holder_id, limit, lease_seconds)` claims a bounded batch.
- PostgreSQL claims use `FOR UPDATE SKIP LOCKED`; all dialects also conditionally update the claim owner and expiry.
- Claims increment attempts and can be acknowledged only by their current owner.
- Failed handling can release the claim with a bounded error string for retry.
- Expired claims become eligible again after a worker crash.

Scheduler coordination primitives are implemented:
- `acquire_scheduler_lease(name, holder, ttl)` atomically acquires or renews an exclusive named lease.
- Another holder cannot take an unexpired lease.
- Only the current holder can release it.
- Expired leases can be acquired by a replacement instance.

CI runs the PostgreSQL migration test before tests that create tables, then exercises API, outbox, and scheduler lease behavior. SQLite migration smoke tests remain included.

## Read-only placement preview

`GET /api/v1/scheduler/preview` evaluates queued jobs against currently verified provider capacity. It is deliberately fail-closed: with no provider capacity/quota snapshots configured, every queued job is returned as `blocked` with reason `no_verified_capacity`. It never submits work.

The pure placement policy requires:
- A matching, available capacity offer with all requested CPU/memory/accelerator-memory minimums met.
- A verified quota snapshot with enough available hours for the job's finite runtime.
- An explicit hourly cost quote; a positive estimated cost also requires a job cost cap that covers it.
- Unknown quota, unknown price, missing runtime bounds, and insufficient capacity never qualify.

The preview is planning only. A future scheduler must revalidate snapshots immediately before provider submission and use provider idempotency plus durable execution attempts.

## Deliberate limitations

- Outbox and lease primitives are infrastructure only; no background dispatcher is enabled yet.
- `dispatch_enabled` remains false. No scheduler currently assigns work to a provider.
- `running`, `completed`, and `failed` are reserved states; the current queue API does not claim to transition jobs into them.
- The payload is bounded to 16 KiB and is metadata/artifact references, not executable shell or Python code.
- Idempotent intake does not provide exactly-once provider execution. Dispatch still needs provider idempotency keys, durable job state transitions, worker heartbeats, and recovery rules.
- A temporary single bearer-token gate protects all /api/v1 routes when `OMNIGRID_ENV=production`; this is not multi-user authentication or tenant isolation.
- The browser dashboard does not yet have a production BFF/session integration for that token.
- The cancellation endpoint only cancels queued jobs.

## Next engineering milestone

Implement a scheduler loop that uses the lease and outbox primitives, but keep provider dispatch disabled until provider capability and quota checks are verified. Then add worker registration/heartbeat, durable execution attempts, and checkpoint lifecycle.
