# OMNIGRID Kaggle

A responsive, cross-device control plane for authorized compute workloads across notebook runtimes, GPU clouds, managed ML jobs, Docker hosts, VPS workers and local PCs. Provider-native controls are normalized where possible and preserved as advanced operations.

## Current implementation

- Responsive Next.js dashboard and FastAPI control plane.
- PostgreSQL + SQLite persistence with Alembic migrations through revision 0005.
- Idempotent job intake and atomic transactional outbox.
- Database-backed scheduler lease renewal, independent worker, and heartbeat registry.
- Durable execution-attempt ledger with provider idempotency, active-attempt fencing and job state transitions.
- Read-only fail-closed placement preview and worker health endpoint.
- Kaggle CPU/GPU/TPU quota query through official CLI JSON output, with unknown fallback when a resource is not reported.
- Gated Kaggle kernel adapter for reviewed server-side CPU/GPU/TPU templates, including CPU and GPU smoke-test templates.
- Operator-triggered manual dispatch and status reconciliation endpoints; dispatch disabled by default.
- Opt-in Kaggle CPU/GPU/TPU queue dispatcher in the leased scheduler; a resource is eligible only when the official CLI returns a fresh, consistent quota snapshot. Dispatch requires both switches, an operator-approved template, a finite session-bounded runtime and an explicit zero-dollar job budget.
- S3-compatible artifact store with MinIO in Docker Compose; completed Kaggle outputs are persisted on status reconciliation.
- Short-lived signed checkpoint downloads and size-bounded signed checkpoint uploads for approved internet-enabled templates when a public HTTPS artifact endpoint is configured.
- Automatic multi-session continuation and failed-session recovery for reviewed Kaggle templates that implement the OMNIGRID runtime protocol; scheduler reserves quota per session and resumes from the last verified checkpoint when the provider makes outputs available.
- Reference templates include `provider-templates/kaggle/example-cpu`, `example-gpu`, and `example-gpu-checkpointed`; replace placeholder steps with workload-specific code and framework-specific state serialization for long jobs.
- Kaggle runtime helper for template-managed checkpoint restore/upload, checkpoint intervals, and session-deadline awareness; templates must call its checkpoint API with their own serialization callback.
- Dashboard shows live worker heartbeats, queue metrics, and quota when account query succeeds.
- Provider registry covers 16 provider IDs: Kaggle, Google Colab, Colab Enterprise, Hugging Face Jobs, RunPod, Vast.ai, Modal, AWS Batch, Azure ML, OCI Data Science, Vertex AI Custom Jobs, Lambda Cloud, Paperspace, Docker Engine, SSH VPS and local PC.
- Provider adapters expose provider-native controls including job/session lifecycle, hardware selection, logs, artifacts, storage, quota discovery, cost estimates, and native advanced settings where the provider API supports them.
- Server-side Fernet credential vault and read-only provider connection diagnostics; API responses never return stored provider credentials.
- Provider-specific quota/capacity values preserve unknown and stale states rather than inferring unlimited capacity.
- CI covers migrations, PostgreSQL persistence, worker safety/fencing, provider adapter tests, artifact storage, Compose config and web production build.

## Important current boundary

The 16-provider registry and adapter modules are implemented in this branch, but the production scheduler currently auto-dispatches only the reviewed Kaggle CPU/GPU/TPU workflow. Other provider adapters are not yet wired into automatic multi-provider job placement/failover. The provider connection API is a single-installation admin vault protected by the installation-wide bearer token; it is not multi-tenant and must not be exposed as a public SaaS endpoint until per-user/tenant authorization is added. Provider credentials are stored encrypted using `OMNIGRID_CREDENTIAL_ENCRYPTION_KEY`; set a stable Fernet key in `.env` before connecting providers. Connection tests are read-only and do not create compute resources. The current dashboard does not yet include provider connection forms.



The scheduler worker can automatically dispatch eligible Kaggle CPU/GPU/TPU jobs only when both `OMNIGRID_KAGGLE_DISPATCH_ENABLED=true` and `OMNIGRID_KAGGLE_AUTO_DISPATCH_ENABLED=true` are explicitly set. The server must also have Kaggle credentials, a configured owner and an approved resource-specific template; GPU/TPU require an explicit accelerator. A resource is eligible only when the official Kaggle CLI exposes a fresh, internally consistent quota snapshot. If CPU quota is not exposed for the account, CPU jobs stay queued rather than assuming unlimited CPU capacity. Each job needs a finite runtime, explicit zero-dollar budget and verified remaining quota. The manual operator dispatch endpoint remains separately available when dispatch is enabled.

Quota does not prove immediate capacity. If the CLI/account cannot return a valid quota snapshot, OMNIGRID reports unknown and blocks manual dispatch. The adapter does not execute user-supplied source code. It writes job parameters to a JSON context file for reviewed templates to read as data.

The official CLI supports kernel push (which runs the kernel), status, logs, and output download; it exposes delete rather than a safe run-stop command. OMNIGRID therefore does not treat deletion as cancellation. Output files are stored in the configured private S3-compatible bucket.

Checkpoint restore requires a public HTTPS S3-compatible endpoint reachable from Kaggle. The local MinIO endpoint is private to Docker and is not reachable from Kaggle; without OMNIGRID_ARTIFACT_PUBLIC_ENDPOINT_URL, checkpoint restore is blocked. The runtime SDK enables a reviewed template to upload checkpoints, but the sample smoke-test template does not perform a long-running training workload. Multi-session continuation is available only for templates that explicitly implement the checkpoint protocol; OMNIGRID cannot checkpoint arbitrary Python/model state automatically. Each Kaggle session remains bounded by provider limits, quota gaps can pause a job until the quota window refreshes, and no seamless zero-gap 24/7 compute guarantee is made.

"24/7" describes the target availability of the control plane, not unlimited free Kaggle compute. Continuous compute needs authorized capacity with its own limits and costs.


## Provider connections

Provider credentials are stored in the encrypted server-side vault. Before connecting an account, generate a Fernet key and set `OMNIGRID_CREDENTIAL_ENCRYPTION_KEY` in the API host environment. The key must remain stable and be backed up securely. In production, also set `OMNIGRID_API_ACCESS_TOKEN` and expose the API only over HTTPS.

The API exposes:
- `GET /api/v1/providers`
- `POST /api/v1/providers/{provider_id}/connections`
- `POST /api/v1/providers/{provider_id}/connections/{connection_id}/test`
- `GET /api/v1/providers/{provider_id}/connections/{connection_id}/quota?resource=gpu`
- `GET /api/v1/providers/{provider_id}/connections/{connection_id}/capacity`
- `DELETE /api/v1/providers/{provider_id}/connections/{connection_id}`

Connection tests are read-only; they do not create or rent compute. The vault is currently single-installation/admin-only and the dashboard has no connection forms yet. See [provider connection and credential vault guide](docs/provider-connections.md).

## Local development

1. Copy .env.example to .env.
2. Change POSTGRES_PASSWORD and MINIO_ROOT_PASSWORD.
3. Keep MINIO_ROOT_USER and OMNIGRID_ARTIFACT_ACCESS_KEY aligned; keep MINIO_ROOT_PASSWORD and OMNIGRID_ARTIFACT_SECRET_KEY aligned.
4. Configure Kaggle credentials only on the API host; never paste tokens into chat or commit them.
5. Add reviewed templates under `provider-templates/kaggle`; Compose mounts that directory read-only. Reference templates include `example-cpu`, `example-gpu`, and `example-gpu-checkpointed`.
6. Configure `KAGGLE_KERNEL_OWNER`, `KAGGLE_CPU_TEMPLATE_ID`, `KAGGLE_GPU_TEMPLATE_ID`, and the exact `KAGGLE_GPU_ACCELERATOR` accepted by the Kaggle CLI. Configure TPU equivalents only when the account exposes verified TPU quota and a reviewed template is available.
7. For long-running jobs, configure a publicly reachable HTTPS S3-compatible artifact endpoint, set `OMNIGRID_KAGGLE_CHECKPOINTING_ENABLED=true`, and use an internet-enabled reviewed template that implements the runtime checkpoint protocol.
8. Keep `OMNIGRID_KAGGLE_DISPATCH_ENABLED=false` and `OMNIGRID_KAGGLE_AUTO_DISPATCH_ENABLED=false` until account access, quota, templates, checkpoint uploads and a real smoke test are verified. Enable both only when ready for automatic dispatch.
9. Run `docker compose up --build`.
10. Open http://localhost:3000; API docs: http://localhost:8000/docs. MinIO console: http://localhost:9001.

The Compose worker polls the durable outbox every 10 seconds. Worker liveness is available at /api/v1/scheduler/workers. Quota endpoints: `/api/v1/kaggle/quota?resource=cpu`, `?resource=gpu`, and `?resource=tpu`. Weekly coverage report: `/api/v1/kaggle/capacity`. Do not expose the current API publicly; multi-user authentication and tenant isolation are not complete.
