# Workload queue API

## Current scope

The API accepts workload descriptions and persists them before acknowledging requests. It does not execute arbitrary user code or submit jobs to Kaggle.

Endpoints:
- `POST /api/v1/jobs` — accept a job with an `Idempotency-Key` header.
- `GET /api/v1/jobs` — list jobs and queue counts.
- `GET /api/v1/jobs/{job_id}` — retrieve a job.
- `POST /api/v1/jobs/{job_id}/cancel` — cancel only while queued.
- `GET /api/v1/scheduler/preview` — read-only fail-closed placement preview.
- `GET /api/v1/scheduler/workers` — worker heartbeat and liveness summary.

## Persistence and outbox

PostgreSQL is used by Docker Compose; SQLite remains available for local tests. Alembic migrations create audit/jobs (0001), outbox/scheduler leases (0002), and worker registry (0003).

Job insertion and its `job.accepted` outbox event commit in one transaction. Outbox events are claimed in bounded batches, owner-scoped, and retried after errors or lease expiry. PostgreSQL uses `FOR UPDATE SKIP LOCKED`.

## Scheduler and worker

The Compose worker starts after the API health check (which is reached only after database migrations). It polls every 10 seconds.

Each cycle:
1. Upserts its worker heartbeat.
2. Acquires the exclusive database-backed scheduler lease.
3. Claims a bounded outbox batch.
4. Validates each accepted job record.
5. Writes a `scheduler.deferred` audit event if no verified provider capacity is configured.
6. Acknowledges successfully reconciled events and releases the scheduler lease.

The worker registry records role, status, first-seen time, last heartbeat, and non-secret metadata. `GET /api/v1/scheduler/workers` reports workers as online, stale, or offline; stale means the heartbeat is older than 30 seconds. Graceful shutdown marks the worker offline. A hard crash is detected as stale after the threshold.

This is an active outbox consumer, not a provider dispatcher. Jobs remain queued. No Kaggle execution, arbitrary payload execution, or capacity claim occurs.

## Placement preview

Placement requires matching available resources, verified quota, finite runtime, and explicit cost. Unknown capacity/quota/cost fails closed. Preview never submits work.

## Deliberate limitations

- `dispatch_enabled` remains false.
- No Kaggle execution lifecycle or machine-readable quota integration is verified.
- No durable execution attempts, provider idempotency, checkpoints, restore, or traffic cutover.
- Outbox processing is at-least-once; handlers must remain idempotent.
- The temporary production bearer token is not multi-user authentication or tenant isolation.
- The dashboard still needs a production BFF/session integration.

## Next milestone

Add durable execution-attempt records and provider idempotency, then validate the official Kaggle kernel submission/status lifecycle before enabling dispatch.
