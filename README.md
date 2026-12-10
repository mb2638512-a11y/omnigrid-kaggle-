# OMNIGRID Kaggle

A responsive, cross-device control plane for authorized compute workloads. Kaggle is the first provider adapter target; the architecture is provider-neutral.

## Product objective

Submit a workload once. OMNIGRID should validate resource needs and budget, select eligible provider capacity, persist execution state, monitor workers, checkpoint recoverable work, and resume or queue jobs as capacity changes.

"24/7" means the control plane and durable job management can remain available. It does not make Kaggle free compute unlimited. Guaranteed continuous compute requires authorized paid/reserved capacity or user-owned hardware.

## Current implementation

- Responsive Next.js dashboard and FastAPI control plane.
- Kaggle CLI diagnostics, own-kernel listing, status, and logs (read-only).
- SQLAlchemy database layer with PostgreSQL and SQLite support.
- Alembic migrations: audit/jobs schema, transactional outbox, and scheduler leases.
- Job intake atomically writes the job and its outbox event; duplicate requests converge on one idempotent record.
- Outbox worker primitives: bounded claims, ownership, expiry, retry, and acknowledgement.
- Scheduler lease primitives: exclusive named lease, renewal, expiry and owner-only release.
- Provider-neutral CPU/GPU/TPU contracts and warm-standby rotation policy.
- CI migration and PostgreSQL/API/scheduler tests plus Next.js production build.

## Not implemented yet

- Active background scheduler/event consumer or provider dispatch.
- Live Kaggle execution lifecycle and account quota discovery.
- Worker registration/heartbeat, fencing, checkpoint/restore, and traffic cutover.
- Full user authentication, tenant isolation, production BFF, backup/restore operations.
- Additional provider adapters and production deployment.

The current queue and outbox are durable foundations, not a live compute execution service. No provider execution is enabled.

## Architecture

- `apps/web`: Next.js responsive PWA.
- `apps/api`: FastAPI control plane.
- `apps/api/migrations`: Alembic schema migrations.
- `apps/api/app/providers`: provider-neutral adapter contracts.
- `docs/24-7-compute-architecture.md`: target architecture.
- `docs/workload-queue.md`: queue, outbox, and scheduler lease behavior.

## Local development

1. Copy `.env.example` to `.env`.
2. Set a strong local `POSTGRES_PASSWORD`.
3. Configure Kaggle credentials only in the API host environment.
4. Run `docker compose up --build`.
5. Open `http://localhost:3000`; API docs: `http://localhost:8000/docs`.

Do not expose the current API publicly; full authentication and tenant isolation are not complete.

## Safety and capacity

Use documented provider APIs and authorized account operations only. Never bypass quotas or rely on undocumented interactive session controls. Unknown quota remains unknown. No paid resource is enabled without explicit approval.
