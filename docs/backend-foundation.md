# Backend foundation

## Current implementation

- FastAPI control plane with PostgreSQL/SQLite persistence and Alembic migrations.
- Docker Compose PostgreSQL, API, independent scheduler worker, and web app.
- Kaggle CLI diagnostics, own-kernel listing/status/logs; read-only.
- Durable job intake with idempotency keys and atomic job + outbox insertion.
- Outbox claim/ack/retry with ownership and expiry.
- Exclusive scheduler lease with renewal, expiry, and owner-only release.
- Active outbox reconciliation worker. It audits accepted jobs and leaves them queued while verified provider capacity is unavailable.
- Read-only fail-closed placement preview.
- Responsive dashboard and API CI.

## Worker behavior

The Compose worker starts only after the API health check succeeds, ensuring Alembic migrations have run. It polls every 10 seconds, acquires a database-backed scheduler lease, claims outbox events, validates job records, writes audit events, and acknowledges successfully reconciled events. Failed events are released for retry. No job is submitted to Kaggle and no payload is executed.

## Verified Kaggle interface

The official Kaggle CLI integration currently enables diagnostics, own-kernel listing, status, and logs only. Kernel push is not enabled. Account quota remains unknown until a stable machine-readable quota interface is verified. No generic interactive session start/stop control is claimed.

## Remaining production work

- Durable execution attempts, provider idempotency, worker registration/heartbeat and fencing.
- Verified Kaggle kernel submission and status lifecycle.
- Checkpoint/restore and graceful worker rotation.
- Backup/restore, connection-pool tuning, monitoring and operational runbooks.
- Full user authentication, tenant isolation, rate limits and production BFF.

Do not expose the current API publicly or represent it as a 24/7 compute service yet.
