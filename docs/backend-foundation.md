# Backend foundation

## Current implementation

- FastAPI control plane with PostgreSQL/SQLite persistence and Alembic migrations through 0004.
- Docker Compose PostgreSQL, API, independent scheduler worker, and web app.
- Kaggle CLI diagnostics, own-kernel listing/status/logs.
- Weekly GPU/TPU quota query through the official Kaggle CLI JSON format; invalid/missing data remains unknown.
- Durable idempotent job intake and atomic transactional outbox.
- Bounded outbox claims, owner-scoped ack/retry, scheduler lease renewal, and worker heartbeats.
- Worker registry with stale-worker detection and graceful offline status.
- Durable execution-attempt records, provider-scoped idempotency, and atomic attempt/job transitions.
- Gated Kaggle kernel adapter for reviewed local templates; disabled by default and not yet connected to scheduler dispatch.
- Read-only fail-closed placement preview and responsive dashboard with live worker health and quota snapshots.

## Worker behavior

The Compose worker starts only after the API is healthy, ensuring Alembic migrations have run. It polls every 10 seconds, records a unique worker heartbeat, acquires and renews the scheduler lease, reconciles accepted outbox events, writes audit records, and leaves jobs queued while provider capacity is unverified. The API reports stale workers after 30 seconds without a heartbeat. No job is dispatched by the worker yet.

## Kaggle adapter boundary

The adapter uses the official Kaggle CLI kernels push, kernels status, and kernels logs commands. Submission is gated by a server-side flag, server-side credentials, an owner setting, a finite runtime limit, and a reviewed template directory. It creates private per-attempt kernel references and checks status before push to avoid a duplicate version after a lost submit response.

The official CLI also exposes the top-level quota command with JSON output. OMNIGRID parses GPU/TPU used, remaining, total hours, and refresh time into verified quota snapshots only when all required fields are present. A CLI/auth/format failure yields unknown. Quota alone does not prove immediate capacity, so discover_capacity still returns no offers.

Output download is not yet connected to durable object storage. The CLI reference lists kernel deletion but no safe execution-stop command; OMNIGRID does not map deletion to cancellation. Dispatch remains disabled and scheduler integration is not complete.

## Remaining production work

- Verify quota output against the actual connected Kaggle account and installed CLI version.
- Add a verified live capacity/availability source or require operator approval for each submission.
- Wire dispatcher only after quota/capacity/cost and idempotency are proven.
- Persist downloaded outputs to object storage with checksums, limits, and retention.
- Worker execution fencing and lease-expiry recovery.
- Checkpoint/restore and graceful worker rotation.
- Backup/restore, monitoring, rate limits, full user authentication, tenant isolation, and production BFF.

Do not expose the current API publicly or represent it as a 24/7 compute service yet.
