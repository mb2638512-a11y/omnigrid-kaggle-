# Workload queue API

## Current scope

The API accepts workload descriptions and persists them before acknowledging requests. It does not execute arbitrary user code.

Endpoints:
- POST /api/v1/jobs — accept a job with an Idempotency-Key header.
- GET /api/v1/jobs — list jobs and queue counts.
- GET /api/v1/jobs/{job_id} — retrieve a job.
- GET /api/v1/jobs/{job_id}/attempts — inspect durable execution attempts.
- GET /api/v1/jobs/{job_id}/attempts/{attempt_id}/artifacts/{index} — download only an artifact URI recorded on that attempt.
- POST /api/v1/jobs/{job_id}/dispatch — operator-triggered Kaggle submission, disabled by default.
- POST /api/v1/jobs/{job_id}/attempts/{attempt_id}/refresh — reconcile a submitted attempt with Kaggle status and collect outputs.
- POST /api/v1/jobs/{job_id}/cancel — cancel only while queued.
- GET /api/v1/scheduler/preview — read-only fail-closed placement preview.
- GET /api/v1/scheduler/workers — worker heartbeat and liveness summary.
- GET /api/v1/kaggle/quota?resource=gpu or tpu — query the current account's weekly accelerator quota.

## Manual dispatch guardrails

Manual dispatch requires the server-side feature flag, valid server-side Kaggle credentials, a configured owner and approved template root, a GPU/TPU job, finite runtime within the configured cap, explicit zero-dollar budget, an approved template_id, and a verified quota snapshot sufficient for the requested runtime. It is an operator action protected by the API access dependency; it is not called by the background scheduler. Unknown quota blocks dispatch.

Submission uses a deterministic provider idempotency key and checks the kernel status before pushing. The adapter injects a bounded JSON-only omnigrid-job.json context file beside the approved source. Checkpoint restore is passed as a short-lived pre-signed S3 GET URL only if the reviewed template has internet access explicitly enabled. A database-backed attempt lease fences one dispatcher; only the current lease owner may record provider acceptance or an uncertain outcome. If a dispatcher dies, another can take over after lease expiry and reconcile the same provider reference. If the outcome is uncertain, the attempt is retained as unknown so a later dispatch request can reconcile before attempting another push. A refresh endpoint reads provider status and persists running/completed/failed transitions. On completion, the endpoint downloads output files and persists them in the private object store. No automatic cancellation is claimed.

## Persistence and outbox

PostgreSQL is used by Docker Compose; SQLite remains available for local tests. Alembic migrations create audit/jobs (0001), outbox/scheduler leases (0002), worker registry (0003), and execution attempts (0004).

Job insertion and its job.accepted outbox event commit in one transaction. Outbox events are claimed in bounded batches, owner-scoped, and retried after errors or lease expiry. PostgreSQL uses FOR UPDATE SKIP LOCKED.

## Execution attempt ledger

Attempts are prepared separately from submission. Each attempt has a job-scoped attempt number, provider, provider idempotency key, worker ID, lease expiry, provider execution reference, status, error and result fields. Provider idempotency keys are unique per provider. Provider acceptance moves the attempt to submitted and the job to running in one transaction. Terminal results update both records atomically. Replaying the same terminal result is safe; changing a terminal outcome is rejected. A job can have at most one active prepared/submitted/running/unknown attempt.

## Scheduler and worker

The Compose worker polls every 10 seconds, uses unique worker IDs, sends heartbeats, acquires and renews a database-backed scheduler lease, and reconciles accepted outbox events. It leaves jobs queued when no verified provider capacity exists. Manual dispatch is separate from this worker.

The worker registry reports online, stale (heartbeat older than 30 seconds), and offline workers. Graceful shutdown marks the worker offline. Hard crashes become stale.

## Quota and artifact storage

The Kaggle quota adapter reads the official top-level quota command with JSON output. GPU/TPU snapshots become verified only when resource, used, remaining, total, and refresh data parse correctly. Missing entries, auth errors, CLI errors, and unsupported output remain unknown. A quota snapshot is not a live capacity offer.

MinIO provides a local S3-compatible bucket in Docker Compose. The artifact store supports S3/MinIO upload and download, rejects path traversal and symlinks, and enforces file-count and size limits. Kaggle output collection uses the CLI output command and stores files under kaggle/<owner>/<kernel>/outputs. Checkpoint/restore and retention policies are not implemented yet.

## Deliberate limitations

- Automatic scheduler dispatch remains disabled.
- Manual dispatch is disabled by default and requires explicit server-side opt-in.
- No verified live capacity/availability source.
- No checkpoint/restore or traffic cutover.
- The temporary production bearer token is not multi-user authentication or tenant isolation.
- The dashboard still needs a production BFF/session integration.

## Next milestone

Verify one controlled template run and output retrieval against the actual Kaggle account, then implement checkpoint/restore and automatic scheduling only after capacity and recovery are verified.
