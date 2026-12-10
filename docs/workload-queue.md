# Workload queue API

## Current scope

The API accepts workload descriptions and persists them before acknowledging requests. It does not execute arbitrary user code.

Endpoints:
- POST /api/v1/jobs — accept a job with an Idempotency-Key header.
- GET /api/v1/jobs — list jobs and queue counts.
- GET /api/v1/jobs/{job_id} — retrieve a job.
- GET /api/v1/jobs/{job_id}/attempts — inspect durable execution attempts.
- POST /api/v1/jobs/{job_id}/cancel — cancel only while queued.
- GET /api/v1/scheduler/preview — read-only fail-closed placement preview.
- GET /api/v1/scheduler/workers — worker heartbeat and liveness summary.
- GET /api/v1/kaggle/quota?resource=gpu or tpu — query the current account's weekly accelerator quota.

## Persistence and outbox

PostgreSQL is used by Docker Compose; SQLite remains available for local tests. Alembic migrations create audit/jobs (0001), outbox/scheduler leases (0002), worker registry (0003), and execution attempts (0004).

Job insertion and its job.accepted outbox event commit in one transaction. Outbox events are claimed in bounded batches, owner-scoped, and retried after errors or lease expiry. PostgreSQL uses FOR UPDATE SKIP LOCKED.

## Execution attempt ledger

Attempts are prepared separately from submission. Each attempt has a job-scoped attempt number, provider, provider idempotency key, worker ID, lease expiry, provider execution reference, status, error and result fields. Provider idempotency keys are unique per provider. Provider acceptance moves the attempt to submitted and the job to running in one transaction. Terminal results update both records atomically. Replaying the same terminal result is safe; changing a terminal outcome is rejected.

The ledger is storage and state-transition infrastructure only. No attempt is currently created by the scheduler because provider dispatch is disabled.

## Scheduler and worker

The Compose worker starts after the API health check (which is reached only after migrations). It polls every 10 seconds, uses unique worker IDs, sends heartbeats, acquires and renews a database-backed scheduler lease, and reconciles accepted outbox events. It leaves jobs queued when no verified provider capacity exists.

The worker registry reports online, stale (heartbeat older than 30 seconds), and offline workers. Graceful shutdown marks the worker offline. Hard crashes become stale.

## Kaggle quota and adapter

A separate adapter queries the official top-level Kaggle quota command with JSON output. GPU/TPU snapshots become verified only when resource, used, remaining, total, and refresh data parse correctly. Missing entries, auth errors, CLI errors, and unsupported output remain unknown. A quota snapshot is not a live capacity offer; the scheduler does not infer that a GPU/TPU is immediately available.

The kernel adapter is implemented against the official CLI for pre-approved server-side templates. It uses kernels push, kernels status, and kernels logs; dispatch is disabled by default and not wired to the scheduler. It refuses arbitrary user source, requires a finite runtime, creates private kernel references, and reconciles a prior kernel status before pushing again with the same idempotency key.

Output download is not yet connected to durable object storage. The CLI exposes kernel deletion but no safe run-stop command, so deletion is not treated as cancellation.

## Deliberate limitations

- dispatch_enabled remains false in the scheduler.
- No verified live capacity/availability source.
- No durable object storage for output/checkpoints.
- No worker execution fencing or checkpoint/restore/traffic cutover.
- The temporary production bearer token is not multi-user authentication or tenant isolation.
- The dashboard still needs a production BFF/session integration.

## Next milestone

Verify the real Kaggle account's quota output and a controlled template run, then wire dispatch only after output persistence, reconciliation, and recovery are tested.
