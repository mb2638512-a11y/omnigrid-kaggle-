# OMNIGRID 24/7 Compute Architecture

## Product objective

OMNIGRID is a provider-neutral compute control plane. A user submits a workload once; OMNIGRID validates it, places it in a durable queue, chooses an eligible provider, tracks its resource budget, checkpoints progress, and recovers or retries it when a worker or provider becomes unavailable.

"24/7" means the control plane, queue, state, and monitoring remain available continuously and the scheduler keeps making progress whenever eligible capacity exists. It does **not** mean free compute is unlimited, that Kaggle quotas can be bypassed, or that every arbitrary process can be migrated without interruption.

## Non-negotiable architecture boundary

- Control plane and application gateway run on stable, independently operated infrastructure.
- Kaggle is an elastic/best-effort notebook and batch worker provider, not the public production web-server tier.
- A provider is eligible only through documented, authorized APIs and the user's own credentials/entitlements.
- No account rotation, quota evasion, hidden browser automation, or undocumented session-control endpoint.
- When no eligible capacity exists, preserve the job and checkpoint, then queue, pause, or request approved paid capacity. Never report a false "running" state.
- Strict continuous GPU service requires reserved/paid capacity or user-owned hardware with a real availability commitment.

## Logical topology

```text
Web / Mobile / CLI
       |
API Gateway + Auth + Rate Limits (always-on)
       |
Workload API ---- PostgreSQL (users, jobs, budgets, provider inventory, audit)
       |                         |
       |                    Redis / durable queue
       |                         |
       +---- Scheduler + Quota Ledger + Policy Engine
                         |
          +--------------+----------------+
          |              |                |
       Kaggle        User-owned        Cloud providers
       adapter       agent adapter     GPU / CPU / TPU
          |              |                |
          +--------------+----------------+
                         |
             Object storage / checkpoints
                         |
             Worker heartbeat + telemetry
```

## Availability contract

1. **Control-plane SLO:** target 99.9% monthly availability after deployment on redundant managed infrastructure. This is a target, not a current guarantee.
2. **Job durability:** accepted jobs and state transitions are persisted before acknowledgement.
3. **Worker availability:** best effort for free/spot providers; reserved capacity for workloads requiring a stronger commitment.
4. **Execution semantics:** at-least-once dispatch with idempotency keys. Exactly-once execution is not promised.
5. **Recovery:** restart from the latest application checkpoint. A workload that cannot checkpoint may restart from its beginning or remain paused.
6. **Continuity:** stateless requests can be routed to a replacement; in-memory state and long-running streams need application-level replication and cannot be assumed seamless.

## Workload classes and placement

| Class | Examples | Placement policy |
|---|---|---|
| Interactive/API serving | user-facing APIs, chat, webhooks | stable always-on CPU/GPU service; never Kaggle-only |
| GPU inference | model serving, embeddings | reserved GPU first for strict SLO; otherwise eligible on-demand/spot |
| Batch AI | training, evaluation, image batches | Kaggle first when eligible; then approved cloud/owned workers |
| Notebook/data science | notebook runs, data processing | Kaggle CPU/GPU/TPU within account limits |
| Long-running jobs | large training, ETL | checkpointable worker pool; provider fallback |
| Control-plane services | scheduler, database, queue, gateway | independent stable infrastructure |

Each workload declares: resource class, CPU/RAM/VRAM/accelerator needs, max runtime, estimated cost ceiling, priority, retry policy, checkpoint support, data locality, and required availability class.

## Provider adapter contract

Every adapter must expose:
- `discover_capacity()`: provider's currently advertised/eligible capacity.
- `read_quota()`: authoritative quota/entitlement and reset data, or explicitly return unknown.
- `submit(job)`: create a provider execution using documented APIs.
- `get_status(execution_id)` and `get_logs(execution_id)`.
- `cancel(execution_id)`: graceful cancellation where supported.
- `collect_outputs(execution_id)`: persist outputs to durable object storage.
- `capabilities()`: supported accelerators, limits, regions, checkpoint and network behavior.

Adapters must never infer quota from a marketing page or fabricate session controls. Kaggle's initial adapter remains read-only until its documented execution lifecycle is verified end-to-end. Kernel push/run is a finite notebook execution path, not a generic interactive worker daemon.

## Quota ledger and admission control

Maintain a separate ledger per provider account, resource type, and quota window:
- limit, consumed, reserved, available, reset timestamp, observation timestamp, confidence/source.
- Unknown values remain unknown; they are not treated as infinity.
- Reserve capacity atomically before dispatch; release reservation on failed submission.
- Reconcile actual usage after completion and periodically from provider APIs.
- Enforce per-user budgets, global spend caps, concurrency limits, and fair-share scheduling.
- Do not dispatch a job if it would violate the user's configured budget or provider policy.

## Scheduler loop

1. Read pending jobs and provider health.
2. Reject or hold jobs whose resource request or budget is invalid.
3. Rank eligible providers by capability fit, remaining quota, queue latency, reliability, data locality, and cost.
4. Atomically reserve capacity and create an execution record.
5. Submit with an idempotency key; persist provider execution ID.
6. Monitor heartbeat, status, runtime, quota, and output.
7. On failure: checkpoint if possible, mark execution failed/lost, apply bounded retry/backoff, and re-place only on an eligible provider.
8. If no capacity: leave job queued/paused and explain why in the dashboard.

## Rotation and failover

- Start replacement workers only when the provider allows it and quota/cost reservations succeed.
- Restore durable checkpoint and artifacts; run readiness and workload-specific smoke tests.
- Shift new requests only after readiness; drain in-flight work on the old worker.
- Keep old capacity during a bounded verification grace period where affordable and permitted.
- If replacement capacity is unavailable, do not pretend a handoff occurred. Continue on old worker if possible, otherwise checkpoint and pause.
- A warm standby is not free: it consumes quota or money and must be included in admission control.

## Data and security

- PostgreSQL is the source of truth for jobs, executions, quotas, provider accounts, reservations, and audit.
- Redis is for dispatch/short-lived coordination; use a durable queue or transactional outbox so a Redis restart cannot lose accepted jobs.
- Object storage holds inputs, artifacts, logs, and checkpoints; never rely on a notebook's ephemeral filesystem as the only copy.
- Secrets stay server-side in a secret manager. Encrypt provider credentials at rest; never return them to the browser or logs.
- Use tenant isolation, RBAC, audit trails, signed worker registration, short-lived worker tokens, TLS, rate limits, and per-tenant spend limits.
- Workers receive scoped job credentials and only the data they need.

## Suggested production deployment

- 2+ API replicas behind a managed load balancer.
- 2 scheduler replicas using PostgreSQL advisory locks/leases; only one owns a given scheduling partition at a time.
- Managed PostgreSQL with backups and point-in-time recovery.
- Managed Redis plus transactional outbox / durable queue.
- S3-compatible object storage for artifacts and checkpoints.
- Independent worker agents for user-owned machines and supported cloud providers.
- Metrics, logs, traces, alerting, and a dead-letter queue.

The control plane itself must not depend on Kaggle being online.

## Delivery sequence

### Phase A — Kaggle truth and safe execution
- Verify Kaggle authentication from the server.
- Confirm documented kernel push/run/status/log/output behavior with a harmless test notebook.
- Record actual account-visible accelerator options, quota, reset behavior, and failures.
- Keep quota unknown where no reliable machine-readable source exists.
- Do not attempt browser-session automation or unsupported interactive start/stop.

### Phase B — durable job platform
- PostgreSQL schema and migrations.
- Workload API, durable queue/outbox, idempotent dispatch, execution history.
- Object storage and checkpoint contract.
- Worker heartbeat and logs.

### Phase C — real scheduler
- Capacity discovery and quota reservations.
- Placement scoring, retry/backoff, dead-letter queue.
- Budget enforcement, per-user fairness, admin controls.

### Phase D — continuous compute
- Add a user-owned worker agent and one documented cloud provider adapter.
- Add stable API serving separately from batch compute.
- Add warm standby and tested cutover for workloads that support it.
- Add more providers only after conformance tests pass.

### Phase E — production hardening
- Multi-tenant authentication/RBAC, secret management, abuse controls.
- Load, chaos, provider outage, quota exhaustion, and recovery tests.
- Backups, restore drills, monitoring, and SLO reporting.

## Acceptance criteria for "24/7-ready"

- API and dashboard stay available during Kaggle outage.
- An accepted job survives API, scheduler, Redis, and worker restarts.
- Quota unknown/exhausted is displayed honestly and prevents unsafe dispatch.
- Duplicate scheduler execution cannot create duplicate billable jobs.
- Failed workers can resume from a verified checkpoint or safely restart.
- A provider outage does not erase jobs or outputs.
- Spend caps and per-user quotas are enforced.
- At least one non-Kaggle execution provider is tested before claiming continuous compute.
- End-to-end tests demonstrate the claimed availability tier; no free-tier quota is described as unlimited.
