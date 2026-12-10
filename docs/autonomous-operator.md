# OMNIGRID Autonomous Operator

## Goal

OMNIGRID is moving from a provider dashboard to an autonomous compute operations
platform. A persistent control plane supervises its own services and coordinates
external compute providers. The operator LLM is a planner and reasoning layer;
it is not the authority for security, quota, billing, or execution.

## Runtime topology

- **Control plane:** FastAPI, PostgreSQL, durable outbox, scheduler and worker.
- **Operator LLM:** OpenAI-compatible endpoint. Local default is Ollama on the
  persistent host. A hosted compatible endpoint can be configured as a fallback.
- **Compute plane:** Kaggle first, then separately integrated providers and
  explicitly enrolled user-owned machines.
- **Artifact plane:** S3-compatible object storage for checkpoints, model files,
  logs and outputs.
- **Policy engine:** deterministic rules validate every proposed action before
  an executor can perform it.
- **Audit plane:** every plan, decision, approval, provider action and result is
  recorded with actor, timestamp, input fingerprint and outcome.

The LLM must run on the persistent control-plane host or a stable inference
service, not inside a Kaggle notebook. Kaggle sessions are temporary and quota
limited, so hosting the supervisor there would make it disappear when its worker
session ends.

## Operator responsibilities

1. Monitor API, database, object storage, scheduler and worker heartbeats.
2. Inspect provider health, quotas, capabilities and observed costs.
3. Classify jobs by CPU/GPU/TPU, memory, duration, internet and storage needs.
4. Recommend placement and failover only to providers with verified capability
   and available capacity.
5. Break long jobs into resumable units when the workload implements checkpointing.
6. Verify checkpoint manifests, artifact integrity and job identity before resume.
7. Detect stalled workers, repeated failures, quota exhaustion and storage pressure.
8. Summarize incidents and propose safe remediation.
9. Learn from outcomes using audit history and measured provider performance.
10. Expose a natural-language operations console for the owner.

## Safe autonomy levels

- **Level 0 — Observe:** health, quota, queue, worker and cost telemetry.
- **Level 1 — Recommend:** LLM generates structured plans and incident summaries.
- **Level 2 — Reversible automation:** restart an OMNIGRID-owned worker, refresh
  status, retry an idempotent read, or requeue a verified checkpoint after policy
  checks.
- **Level 3 — Guarded execution:** provider submissions within an explicit
  user-approved budget, resource allowlist and finite job policy.
- **Human approval required:** purchases, paid capacity, budget increases,
  credentials/secrets, account creation, public exposure, destructive storage
  actions, data deletion, security policy changes, and changes to provider terms.

The LLM never receives raw provider credentials, database passwords, signing keys,
or unrestricted shell access. Job payloads, logs, notebook output, datasets and
provider responses are untrusted inputs and must not override system policy.

## LLM model strategy

- Local Ollama model is the default for private routine planning.
- Configure model name and OpenAI-compatible URL independently of the scheduler.
- Optional hosted model endpoint may be used as a fallback, subject to explicit
  privacy and cost policy.
- The model is replaceable; no provider-specific model dependency is built in.
- A small local model can classify, summarize and propose plans. Complex incident
  analysis may route to a stronger configured model.
- The model must return schema-validated JSON. Free-form text is never directly
  executed as an action.

## Execution contract

The planner may only propose allowlisted action names. A deterministic policy
engine must re-check current state, authorization, idempotency, quota freshness,
resource compatibility, maximum runtime and budget at execution time. Every
action has a timeout, retry ceiling, audit event and rollback/compensation plan
where possible. Unknown capacity is not capacity. A checkpoint is valid only when
its manifest matches the expected job, attempt, schema and artifact checksum.

## Current implementation status

This branch adds the configurable OpenAI-compatible LLM client, an allowlisted
structured operator-plan schema, and the initial architecture/security contract.
The plan endpoint and persistent autonomous executor are follow-on implementation
steps; this commit does not claim that autonomous actions are already running.
Ollama is an optional persistent model runtime and must be started with the
ai Compose profile.

## Start the local model runtime

1. Copy .env.example to .env and set OMNIGRID_LLM_MODEL.
2. Start the normal stack.
3. Start the stack and optional model runtime with: docker compose --profile ai up -d.
4. The ai profile's one-shot model-init service automatically pulls the configured model into the persistent Ollama volume.
5. Configure OMNIGRID_LLM_BASE_URL=http://ollama:11434/v1 for API/worker containers (the example .env already does this).
6. Keep the LLM endpoint private to the Compose network; do not expose it publicly.

The selected model is a small starter model, not a guarantee of high-quality
autonomous reasoning. Benchmark it on the actual host and swap it through config.
qwen2.5:1.5b is only a default example; the model can be changed without code.
