# OMNIGRID Kaggle

A responsive, cross-device control plane for authorized compute workloads. Kaggle is the first provider target; the architecture is provider-neutral.

## Current implementation

- Responsive Next.js dashboard and FastAPI control plane.
- PostgreSQL + SQLite persistence with Alembic migrations through revision 0004.
- Idempotent job intake and atomic transactional outbox.
- Database-backed scheduler lease renewal, independent worker, and heartbeat registry.
- Durable execution-attempt ledger with provider idempotency and job state transitions.
- Read-only fail-closed placement preview and worker health endpoint.
- Kaggle weekly GPU/TPU quota query through official CLI JSON output, with unknown fallback.
- Gated Kaggle kernel adapter for pre-approved server-side templates.
- Operator-triggered manual dispatch and status reconciliation endpoints; dispatch disabled by default.
- S3-compatible artifact store with MinIO in Docker Compose; Kaggle outputs are downloaded and persisted on status reconciliation.
- Dashboard shows live worker heartbeats, queue metrics, and quota when account query succeeds.
- CI covers migrations, PostgreSQL persistence, worker safety, provider adapter tests, artifact storage and web production build.

## Important current boundary

The scheduler worker is still an outbox reconciler and does not dispatch jobs. Manual Kaggle dispatch is a guarded operator action, not automatic scheduling. It requires an explicit server-side feature flag, credentials, verified GPU/TPU quota, a zero-dollar budget, and an approved template. It is not enabled by default.

Quota does not prove immediate capacity. If the CLI/account cannot return a valid quota snapshot, OMNIGRID reports unknown and blocks manual dispatch. The adapter does not execute user-supplied source code. It injects job parameters as JSON data in omnigrid-job.json; approved templates must never eval/exec those values. Checkpoint URLs are short-lived and must not be printed or copied into outputs.

The official CLI supports kernel push (which runs the kernel), status, logs, and output download; it exposes delete rather than a safe run-stop command. OMNIGRID therefore does not treat deletion as cancellation. Output files are stored in the configured private S3-compatible bucket. Checkpoint creation/restore and traffic cutover are still pending.

"24/7" describes the target availability of the control plane, not unlimited free Kaggle compute. Continuous compute needs authorized capacity with its own limits and costs.

## Local development

1. Copy .env.example to .env.
2. Change POSTGRES_PASSWORD and MINIO_ROOT_PASSWORD.
3. Keep MINIO_ROOT_USER and OMNIGRID_ARTIFACT_ACCESS_KEY aligned; keep MINIO_ROOT_PASSWORD and OMNIGRID_ARTIFACT_SECRET_KEY aligned.
4. Configure Kaggle credentials only on the API host.
5. Place reviewed templates under KAGGLE_KERNEL_TEMPLATE_ROOT, each with kernel-metadata.json and its declared code file.
6. Keep OMNIGRID_KAGGLE_DISPATCH_ENABLED=false until account access, quota and template behavior are verified.
7. Run docker compose up --build.
8. Open http://localhost:3000; API docs: http://localhost:8000/docs. MinIO console: http://localhost:9001.

The Compose worker polls the durable outbox every 10 seconds. Worker liveness is available at /api/v1/scheduler/workers. Quota endpoints: /api/v1/kaggle/quota?resource=gpu and ?resource=tpu. Do not expose the current API publicly; multi-user authentication and tenant isolation are not complete.
