# OMNIGRID Kaggle

A responsive, cross-device control plane for authorized compute workloads. Kaggle is the first provider target; the architecture is provider-neutral.

## Current implementation

- Responsive Next.js dashboard and FastAPI control plane.
- PostgreSQL + SQLite persistence with Alembic migrations through revision 0004.
- Idempotent job intake and atomic transactional outbox.
- Database-backed scheduler lease renewal, independent worker, and heartbeat registry.
- Durable execution-attempt ledger with idempotency keys and atomic job state transitions.
- Read-only fail-closed placement preview and worker health endpoint.
- Kaggle weekly GPU/TPU quota query through the official CLI JSON output, with unknown fallback.
- Gated Kaggle kernel adapter for pre-approved, server-side templates using official CLI push/status/logs.
- Dashboard shows live worker heartbeats, queue metrics, and quota when the account query succeeds.
- CI covers migrations, PostgreSQL persistence, worker safety, provider adapter tests, and web production build.

## Important current boundary

The scheduler worker is still an outbox reconciler and does not dispatch jobs. The Kaggle adapter is implemented but dispatch remains disabled and it is not wired into the scheduler. It accepts only pre-approved server-side template directories; it never writes user payloads into executable source.

Quota is read from the official Kaggle CLI command when available. If the CLI, account, or response format is unsupported, OMNIGRID reports unknown rather than guessing. A verified quota does not mean capacity is available now, so the placement preview remains blocked until a real capacity source is available.

The official CLI supports kernel push (which runs the kernel), status, logs, and output download; it exposes delete rather than a safe run-stop command. OMNIGRID therefore does not treat deletion as cancellation, and output files are not yet persisted to durable object storage.

"24/7" describes the target availability of the control plane, not unlimited free Kaggle compute. Continuous compute needs authorized capacity with its own limits and costs.

## Local development

1. Copy .env.example to .env.
2. Set a strong local POSTGRES_PASSWORD.
3. Configure Kaggle credentials only on the API host.
4. Place reviewed templates under KAGGLE_KERNEL_TEMPLATE_ROOT, each with kernel-metadata.json and its declared code file.
5. Keep OMNIGRID_KAGGLE_DISPATCH_ENABLED=false until account access, quota, template behavior, and output recovery are verified.
6. Run docker compose up --build.
7. Open http://localhost:3000; API docs: http://localhost:8000/docs.

The Compose worker starts after the API is healthy and polls the durable outbox every 10 seconds. Worker liveness is available at /api/v1/scheduler/workers. Quota endpoints: /api/v1/kaggle/quota?resource=gpu and ?resource=tpu. Do not expose the current API publicly; multi-user authentication and tenant isolation are not complete.
