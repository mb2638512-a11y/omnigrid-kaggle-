# Backend foundation

## Current implementation

- FastAPI control plane with PostgreSQL/SQLite persistence and Alembic migrations.
- Docker Compose PostgreSQL, API, independent scheduler worker, and web app.
- Kaggle CLI diagnostics, own-kernel listing/status/logs; read-only.
- Durable idempotent job intake and atomic transactional outbox.
- Bounded outbox claims, owner-scoped ack/retry, and scheduler leases.
- Independent worker loop with worker registry, heartbeats, and graceful offline status.
- Worker liveness endpoint: `GET /api/v1/scheduler/workers`.
- Read-only fail-closed placement preview.
- Responsive dashboard and CI.

## Worker behavior

The Compose worker starts only after the API is healthy, ensuring Alembic migrations have run. It polls every 10 seconds, records a heartbeat, acquires the scheduler lease, reconciles accepted outbox events, writes audit records, and leaves jobs queued while provider capacity is unverified. The API reports stale workers after 30 seconds without a heartbeat. No job is submitted to Kaggle and no payload is executed.

## Verified Kaggle interface

The official Kaggle CLI integration currently enables diagnostics, own-kernel listing, status, and logs only. Kernel push is not enabled. Account quota remains unknown until a stable machine-readable quota interface is verified. No generic interactive session start/stop control is claimed.

## Remaining production work

- Durable execution attempts, provider idempotency, and job state transitions.
- Verified Kaggle kernel submission and status lifecycle.
- Checkpoint/restore and graceful worker rotation.
- Backup/restore, connection-pool tuning, monitoring and operational runbooks.
- Full user authentication, tenant isolation, rate limits and production BFF.

Do not expose the current API publicly or represent it as a 24/7 compute service yet.
