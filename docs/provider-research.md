# Universal provider research and operating policy

Research snapshot: 2026-12-12. Provider quotas and prices change. Published hard limits are separated from dynamic, account-specific, or unpublished limits. This is a provider catalogue, not proof every adapter is implemented or every account connected.

## Product promise
OMNIGRID can avoid arbitrary product-side caps on queued jobs and orchestration workflows, subject to its own infrastructure and backpressure. It cannot make a third-party provider's GPU hours, account quotas, concurrency, session duration, capacity, or billing unlimited. Never bypass provider controls or terms.

## Provider findings

| Provider | Published facts | OMNIGRID handling |
|---|---|---|
| Kaggle | Up to 12h CPU/GPU and 9h TPU sessions; 20GB autosaved working storage; 20m interactive idle. Free accelerators limited and may queue. | Ephemeral notebook workload; checkpoint; show quota unknown unless supported interface exposes it. [Official docs](https://www.kaggle.com/docs/notebooks) |
| Colab Free/Pro | Free max 12h; Pro+ up to 24h continuous execution with sufficient units. Other limits and hardware availability dynamic and unpublished. | Never hard-code remaining GPU hours. [FAQ](https://research.google.com/colaboratory/faq.html) |
| Colab Enterprise | Compute Engine quotas apply. Published request quotas: 600 resource management/min, 60 job/LRO/min, Dataform notebook ops 6000/min; imported notebook approx 20MB. | Query project/region quota and GPU_ALL_REGIONS; charge VM, accelerator and disks. [Quotas](https://docs.cloud.google.com/colab/docs/quotas) [Runtimes](https://docs.cloud.google.com/colab/docs/runtimes) |
| Hugging Face Jobs | Default timeout 30m; configurable. Scheduling wait default 24h, configurable 5s–1d. Requires positive credit balance; billed per minute. | Explicit job timeout/budget; external checkpoint for resume. [Config](https://huggingface.co/docs/hub/jobs-configuration) [Pricing](https://huggingface.co/docs/hub/en/jobs-pricing) |
| RunPod | Usage tiers cap concurrent GPUs/vCPUs; prepaid credits; compute/storage separate; stopped storage may continue billing. | Discover account tier, balance and live offers before launch. [Billing](https://github.com/runpod/docs/blob/main/accounts-billing/billing.mdx) |
| Vast.ai | Marketplace price/capacity varies; compute per second; storage persists while instance exists, even stopped; bandwidth may cost extra. Interruptible offers may pause. | Reprice at launch; checkpoint interruptible work; delete instance to stop storage billing. [Pricing](https://github.com/vast-ai/docs/blob/main/guides/instances/pricing.mdx) |
| Modal | GPU types and multi-GPU counts depend on hardware; supported GPU types can expose up to 8 GPUs/container. | Query workspace limits, timeouts and live availability; do not hard-code universal account limits. [GPU guide](https://modal.com/docs/guide/gpu) |
| AWS Batch | EC2-backed timeout has no maximum; Fargate should not be expected beyond 14 days. Batch quotas include 50 SubmitJob TPS, 50 queues/region, 1M submitted-state jobs/region. | Fetch regional Service Quotas; per-queue backpressure. [Timeouts](https://docs.aws.amazon.com/batch/latest/userguide/job_timeouts.html) [Quotas](https://docs.aws.amazon.com/batch/latest/userguide/service_limits.html) |
| Azure ML | Documented run max 30 days. Quotas subscription/region scoped; GPU VM families may start at zero. Quota is not capacity guarantee. | Read subscription/region/family quota; request increases via Azure. [Quota docs](https://learn.microsoft.com/en-us/azure/machine-learning/how-to-manage-quotas) |
| OCI | Limits depend on tenancy, region, AD and plan; some dynamic. Console Limits, Quotas and Usage is authoritative. | Discover live tenancy limits and shapes; no Always Free GPU promise. [Service limits](https://docs.oracle.com/en-us/iaas/Content/General/service-limits/default.htm) |
| Docker | No universal runtime duration. CPU/memory are unlimited by default unless constrained; cgroups can impose CPU/memory limits. | Enforce OMNIGRID deadlines and resource caps; measure host capacity. [Docker docs](https://docs.docker.com/engine/containers/resource_constraints) |
| SSH VPS / local PC | Host/provider-defined; local PC can sleep or disconnect. | Agent heartbeat and resource telemetry; show offline/stale accurately. |

## Adapter contract
Each provider must implement or explicitly mark unsupported: validate_credentials, get_capabilities, get_quota_snapshot, list_offers/get_capacity, estimate_cost, submit_job, get_job, get_logs, cancel_job, download_artifacts, checkpoint_upload and checkpoint_restore where supported.

Quota metrics carry value, unit, scope, observed_at, source, confidence and reset_at. Unknown is a valid value. Providers differ: notebook sessions are not VMs; serverless GPU jobs are not batch queues; marketplaces are not guaranteed capacity.

## Scheduler policy
- Provider credentials are user-owned, scoped, encrypted server-side, redacted from logs, and revocable.
- Paid compute is disabled by default. Require explicit per-user max spend per job and billing period; atomically reserve estimates before concurrent launches.
- Select only connected, healthy, authorized providers with compatible hardware, region, policy, capacity and budget.
- Re-read live quota/capacity and price before launch. Cache offers 30–60s, quota snapshots up to 5m; label stale data.
- Classify errors AUTH, QUOTA, CAPACITY, BILLING, POLICY, TRANSIENT, USER_INPUT, INTERNAL. Do not retry auth/quota/billing/policy until state changes. Retry transient failures with bounded backoff and jitter.
- Fail over only if workload is portable and checkpointed or safe to restart, and within approved spend.
- Never keep free sessions artificially alive, rotate accounts, spoof identities, evade idle shutdown or bypass provider restrictions.
- Distinguish platform queue acceptance from provider execution. A queued job is not running until provider confirms it.

## Implementation status
This research matrix and registry are metadata foundations. Kaggle has a foundation adapter in the base branch; Docker runtime foundation is in separate draft PR #5. Remaining providers need individual adapters, credentials, contract tests and live account verification. Listing a provider does not mean it is connected or tested.