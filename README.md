# OMNIGRID Kaggle

A responsive, cross-device control plane for authorized compute workloads. Kaggle is the first provider adapter target; the product architecture is provider-neutral.

## Product objective

Submit a workload once. OMNIGRID should validate its resource needs and budget, select an eligible provider, persist execution state, monitor workers, checkpoint recoverable work, and resume or queue jobs as capacity changes.

"24/7" refers to a continuously available control plane and durable job management. It does not make Kaggle free compute unlimited. Continuous compute that requires guaranteed capacity needs authorized paid/reserved resources or user-owned hardware.

## Current implementation

- Responsive Next.js dashboard now reads provider diagnostics and persisted job queue state from the API.
- FastAPI Kaggle diagnostics, own-kernel listing, status, and logs.
- Durable local-development job intake with idempotency keys, list/detail, and queued-job cancellation.
- Provider-neutral CPU/GPU/TPU contracts, quota confidence model, capacity math, and warm-standby rotation policy.
- Architecture docs for control-plane independence, provider adapters, quota ledger, checkpointing, failover, and phased production deployment.
- GitHub Actions API test workflow.

## Not implemented yet

- Live Kaggle notebook push/run lifecycle and actual account quota discovery.
- Provider dispatch/scheduler and worker heartbeat.
- PostgreSQL migrations, transactional outbox, production durable queue, and object storage.
- Checkpoint upload/restore and real traffic cutover.
- User authentication, tenant isolation, public API hardening.
- A non-Kaggle provider adapter and production deployment.

The dashboard and API must not be presented as a live compute execution service until those capabilities are implemented and tested.

## Architecture

- `apps/web`: Next.js App Router responsive PWA.
- `apps/api`: FastAPI control plane.
- `apps/api/app/providers`: provider-neutral adapter contracts.
- `docs/24-7-compute-architecture.md`: target system design and acceptance criteria.
- `docs/workload-queue.md`: current job API contract and limitations.
- Docker Compose for local development.

## Local development

1. Copy `.env.example` to `.env`.
2. Configure Kaggle credentials only in the API host environment.
3. Run `docker compose up --build`.
4. Open `http://localhost:3000`; API docs are at `http://localhost:8000/docs`.
5. Confirm `GET /health`, then inspect `GET /api/v1/kaggle/status`.
6. Submit a metadata-only test job using `POST /api/v1/jobs`.

Do not expose the current API publicly. It does not yet have authentication or tenant isolation.

## Reality and safety

Use documented provider APIs and authorized account operations only. Never bypass quotas, cycle accounts to evade limits, or rely on undocumented interactive session controls. Unknown quota remains unknown. No paid resource may be enabled without explicit approval.
