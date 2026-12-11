# Backend foundation

## Current implementation

- FastAPI control plane with PostgreSQL/SQLite persistence and Alembic migrations through 0004.
- Docker Compose PostgreSQL, MinIO object storage, API, independent scheduler worker, and web app.
- Kaggle CLI diagnostics, own-kernel listing/status/logs, and weekly GPU/TPU quota query.
- Durable idempotent job intake and atomic transactional outbox.
- Bounded outbox claims, owner-scoped ack/retry, scheduler lease renewal, and worker heartbeats.
- Worker registry with stale-worker detection and graceful offline status.
- Durable execution-attempt records, provider-scoped idempotency, one active attempt per job, and dispatcher lease fencing.
- Gated Kaggle kernel adapter for reviewed local templates; operator-triggered manual dispatch is disabled by default.
- A read-only mounted sample GPU smoke-test template; job parameters are injected as JSON data in omnigrid-job.json.
- S3-compatible artifact store with MinIO local development; completed Kaggle kernel outputs are downloaded and uploaded under a per-kernel object prefix.
- Short-lived signed checkpoint download URLs for reviewed internet-enabled templates when a public HTTPS object-store endpoint is configured.
- Read-only fail-closed placement preview and responsive dashboard with live worker health and quota snapshots.

## Worker behavior

The Compose worker starts only after the API is healthy, ensuring Alembic migrations have run. It polls every 10 seconds, records a unique worker heartbeat, acquires and renews the scheduler lease, reconciles accepted outbox events, writes audit records, and leaves jobs queued while provider capacity is unverified. The API reports stale workers after 30 seconds without a heartbeat. Automatic dispatch is not enabled.

## Kaggle adapter boundary

The adapter uses the official Kaggle CLI kernels push, status, logs, and output commands. Manual submission requires a server-side feature flag, server-side credentials, configured owner, finite runtime, reviewed template, explicit zero-dollar budget, and a verified GPU/TPU quota snapshot. It creates private per-attempt kernel references and checks status before push to avoid duplicate versions after a lost response.

The adapter injects a bounded JSON-only omnigrid-job.json context file beside the reviewed source. Templates read parameters as data and must never eval/exec them. A checkpoint URI is converted to a short-lived pre-signed GET URL only when the reviewed template explicitly enables internet access. The signed URL is never logged by OMNIGRID.

The official CLI quota command returns weekly GPU/TPU usage and remaining hours in JSON when the installed CLI/account supports it. Parse/auth failures remain unknown. Quota alone does not prove immediate capacity; automatic scheduling remains blocked.

After a successful kernel status refresh, output files are downloaded to a temporary directory and uploaded to the configured private S3-compatible bucket. MinIO is included in Docker Compose. Object keys are scoped under kaggle/<owner>/<kernel>/outputs. Per-file, aggregate-size, file-count, symlink and path traversal limits are enforced.

The local MinIO endpoint (http://minio:9000) is reachable only inside Docker. Kaggle cannot access it. Checkpoint restore therefore requires OMNIGRID_ARTIFACT_PUBLIC_ENDPOINT_URL to point to an externally reachable HTTPS S3-compatible endpoint; absent that setting, restore is blocked. Checkpoint creation during a live kernel and automatic rotation are not implemented.

The CLI reference lists kernel deletion but no safe execution-stop command; OMNIGRID does not map deletion to cancellation.

## Remaining production work

- Verify quota and one controlled private template run against the actual Kaggle account.
- Add a verified live capacity/availability source before automatic scheduling.
- Checkpoint creation/upload, restore, and graceful worker rotation/traffic cutover.
- Object-store lifecycle retention, backups, checksums, encryption and disaster recovery.
- Worker execution fencing for automatic scheduler claims.
- Rate limits, full user authentication, tenant isolation, and production BFF.

Do not expose the current API publicly or represent it as a 24/7 compute service yet.
