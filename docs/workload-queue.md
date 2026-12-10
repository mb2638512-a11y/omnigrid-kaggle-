# Workload queue API

## Current scope

The API accepts a workload description and persists it before acknowledging the request. It does not execute arbitrary user code or submit jobs to Kaggle.

Endpoints:
- `POST /api/v1/jobs` — accept a job with an `Idempotency-Key` header.
- `GET /api/v1/jobs` — list recent jobs and state counts.
- `GET /api/v1/jobs/{job_id}` — retrieve one job.
- `POST /api/v1/jobs/{job_id}/cancel` — cancel only while queued.
- `GET /api/v1/scheduler/preview` — read-only placement decision.

## Persistence and outbox

The data layer supports PostgreSQL via `DATABASE_URL` and SQLite via `DATABASE_PATH`. Alembic migration 0001 creates audit/jobs; 0002 creates the transactional outbox and scheduler leases.

Job insertion and its `job.accepted` outbox event commit in the same transaction. Outbox events are claimed in bounded batches, owner-scoped, and retried after errors or lease expiry. PostgreSQL uses `FOR UPDATE SKIP LOCKED`.

## Scheduler worker

`python -m app.worker --once` runs one leased reconciliation cycle. The Docker Compose `worker` service runs this loop every 10 seconds after the API is healthy (the API applies migrations before becoming healthy).

The worker:
- Acquires the exclusive `omnigrid-scheduler` lease.
- Claims pending outbox events with a bounded lease.
- Validates that an accepted job record exists.
- Records a `scheduler.deferred` audit event when no verified provider capacity is configured.
- Acknowledges successfully reconciled events; errors are released for retry.
- Releases the scheduler lease after the cycle.

This is an active outbox consumer, not a provider dispatcher. It intentionally leaves jobs in `queued` state. It does not create executions, start Kaggle notebooks, or claim compute capacity. The scheduler can safely be run as multiple replicas because the lease and outbox claims are database-coordinated.

## Read-only placement preview

`GET /api/v1/scheduler/preview` evaluates queued jobs against configured verified provider capacity. With no provider snapshots, jobs are blocked as `no_verified_capacity`. Placement requires matching available resources, verified quota, finite runtime, and an explicit cost quote. Preview never submits work.

## Deliberate limitations

- `dispatch_enabled` remains false.
- No Kaggle execution lifecycle or machine-readable account quota integration is verified.
- No worker registration/heartbeat, fencing token, execution attempts, checkpoint/restore, or traffic cutover.
- Outbox processing is at-least-once; handlers must remain idempotent.
- The temporary production bearer token is not multi-user authentication or tenant isolation.
- The browser dashboard still needs a production BFF/session integration.

## Next milestone

Add durable execution-attempt records and worker heartbeats, then implement the first verified Kaggle submission lifecycle. Provider dispatch must remain disabled until capability, quota, cost, and idempotency behavior are tested.
