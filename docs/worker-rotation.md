# Warm-standby worker rotation

## Target behavior

The intended handoff window is configurable, with a 45-minute default (inside the requested 30–60-minute range). The scheduler should provision a replacement before the current worker's planned end, initialize it, restore a checkpoint or shared-state snapshot, run health checks, switch new requests, verify the replacement, and only then retire the old worker.

## Safety state machine

1. **ACTIVE** — current worker serves workload.
2. **PREWARM** — at the prewarm threshold, request a replacement only if provider quota and capacity permit.
3. **INITIALIZING** — install dependencies, load model/artifacts, restore durable state.
4. **READY** — readiness and application health checks pass.
5. **CUTOVER** — route new work to the replacement; drain in-flight requests on the old worker.
6. **VERIFYING** — keep both workers while checking errors, latency, and job continuity.
7. **RETIRED** — release the old worker only after verification.
8. **DEGRADED** — if quota, capacity, checkpoint, or health checks fail, retain the current worker as long as it remains usable and alert the control plane.

## Important constraints

- The current Kaggle integration is based on the official Kaggle CLI and currently verifies read-only kernel inspection. It does not yet have a verified, supported generic interactive-session start/stop or traffic-routing interface.
- Kaggle notebook runs are finite jobs, not general-purpose always-on application servers. The scheduler must not pretend that an ordinary notebook can be promoted into a zero-downtime web host.
- Starting a second GPU/TPU workload may consume additional quota. A prewarm must be quota-aware and must never try to evade Kaggle limits by cycling accounts or disguising workloads.
- Seamless handoff requires application-level checkpointing or external durable state, idempotent jobs, and a stable gateway/load balancer. Stateless requests are easier to move; long-running in-memory work may not be.
- A 45-minute threshold is a policy default, not a promise that Kaggle will provide another accelerator at that time. If capacity is unavailable, no safe rotation can be guaranteed.
- Do not use Kaggle as the sole production serving tier for a public frontend that requires strict uptime. Keep the frontend/API gateway on reliable hosting; use Kaggle as an elastic batch/worker provider.

## Implementation status

- Added a provider-neutral, testable decision policy in `app/rotation.py`.
- The policy can choose wait, prepare standby, cutover, retain old worker, or block when quota is unavailable.
- This is not yet a live scheduler: provider launch, durable queue, shared checkpoint storage, health probes, gateway routing, and post-cutover retirement still need implementation and real Kaggle validation.
- Production orchestration requires a durable database/queue and a distributed lock so two scheduler replicas cannot launch duplicate workers.
