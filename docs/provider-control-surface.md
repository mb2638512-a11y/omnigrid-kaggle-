# Provider control-surface map

Research snapshot: 2026-12-12. This maps controls that official provider interfaces expose. A listed control is only enabled when the connected account, product, region, plan and API version support it. The UI must render unsupported/unknown as such.

## Universal controls

| Control group | Common OMNIGRID action | Adapter behavior |
|---|---|---|
| Identity | Connect, validate, refresh, revoke | Store scoped user credentials encrypted; never ask user to paste secrets into logs or UI telemetry. |
| Discovery | List runtimes, jobs, instances, hardware, regions, templates, offers | Read-only by default; cache with provider-specific TTL and timestamp. |
| Capacity | GPU/CPU/RAM/storage, region, price, quota, concurrency | Return live offers where supported; distinguish quota from available capacity. |
| Provision | Create runtime/instance/job/endpoint/volume | Show cost estimate, resource spec and destructive side effects before user-authorized provisioning. |
| Lifecycle | Start, stop, restart, cancel, terminate, delete | Do not map unlike operations blindly. For example, Colab session deletion is not runtime deletion. |
| Execution | Submit code/container/notebook, create session, run task | Preserve provider-native options in a typed advanced-settings payload. |
| Observability | Status, logs, metrics, usage, billing | Poll with backoff, use cursors where supported, redact secrets. |
| Data | Upload/download artifacts, volumes, checkpoints, snapshots | Use direct provider storage paths where possible; verify durability and egress costs. |
| Scheduling | Retry, rerun, cron, queue, concurrency, autoscaling | Use native scheduling when available; otherwise OMNIGRID scheduler. Respect provider max concurrency and timeout. |

## Provider-native controls verified in official interfaces

### Kaggle Notebooks
- `kernels push`: upload code/notebook and metadata, start a run; `--no-run` saves a version without executing.
- `--accelerator` selects an eligible accelerator; `--timeout` sets run timeout within Kaggle maximum.
- `kernels update` updates an existing kernel; `kernels pull` downloads code/notebook and metadata.
- The actual selected hardware remains provider-authoritative; retired/ineligible accelerator requests may be remapped or rejected.
- OMNIGRID should expose notebook owner/slug, source artifact, accelerator, timeout, version, run status, output retrieval and logs where available.
- Sources: https://github.com/Kaggle/kaggle-cli/blob/main/docs/kernels.md and https://github.com/Kaggle/kaggle-cli/blob/main/skills/references/kernels.md

### Google Colab MCP
- `list_runtime_specs`, `list_runtimes`, `create_runtime`, `get_runtime`, `delete_runtime`.
- `create_session`, `list_sessions`, `delete_session`, `execute_code`.
- Reuse runtimes and sessions; one session serializes executions. Each execution should use a fresh UUID. Execution call returns after 600 seconds with DEADLINE_EXCEEDED, but code may continue running and keep session busy.
- Runtime creation is quota/capacity limited. Reuse runtime rather than repeatedly creating new ones. `delete_runtime` deletes all runtime files and sessions; destructive action requires explicit user intent.
- `get_subscription` reports Free/Pro/Pro+.
- Sources: https://developers.google.com/colab/api/reference/mcp and https://developers.google.com/colab/api/reference/mcp/tools_list/execute_code

### Hugging Face Jobs
- `run`, `cancel`, `inspect`, `list`, `logs`, `rerun`, `hardware`, `stats`, `ssh`, `expose`, `labels`, and scheduled jobs via CLI/API surfaces.
- Configure hardware flavor, timeout, scheduling timeout, attempts and detached execution.
- Default job timeout is 30 minutes; configurable. Scheduling timeout accepts 5 seconds to 1 day.
- Sources: https://huggingface.co/docs/huggingface_hub/en/package_reference/cli and https://huggingface.co/docs/huggingface_hub/main/en/guides/cli

### RunPod
- REST API v2 (public beta per vendor announcement) is intended to unify Pods, Serverless, volumes, templates, registry credentials, hardware catalog and billing.
- Adapter must introspect the current OpenAPI spec at https://api.runpod.io/v2/openapi.json rather than hard-code a stale API surface.
- Sources: https://www.runpod.io/blog/runpods-rest-api-v2-is-here-one-api-for-your-entire-gpu-stack and https://github.com/runpod/docs/blob/main/api-reference/openapi.json

### Vast.ai
- Official REST API supports offer search, instance creation, listing, update, destroy, account resources and billing.
- Adapter must discover offers at launch, preserve template precedence, and clearly mark destroy as irreversible.
- Sources: https://vast.ai/developers/api and https://github.com/vast-ai/docs/blob/main/api-reference/openapi.yaml

### Modal
- Functions support GPU/CPU/memory, timeouts, retries, concurrency/max containers, scheduling, regions, durable spawn/queues, logs and metrics.
- Function execution timeout can be configured from 1 second to 24 hours. Default 5 minutes.
- Modal volumes provide persistent shared storage; V2 supports many files and concurrent writes from many containers, with same-file last-write-wins caveats.
- Sources: https://modal.com/docs/guide/functions, https://modal.com/docs/guide/timeouts, https://modal.com/docs/guide/volumes

### AWS Batch
- Native job lifecycle includes submit, describe, list, cancel and terminate. Terminate stops STARTING/RUNNING jobs and moves them to FAILED; pre-start jobs are cancelled.
- Sources: https://docs.aws.amazon.com/batch/latest/APIReference/API_TerminateJob.html and https://docs.aws.amazon.com/batch/latest/APIReference/API_SubmitJob.html

### Azure Machine Learning
- REST Jobs API supports create/update, get, list, cancel and delete.
- Sources: https://learn.microsoft.com/en-us/rest/api/azureml/jobs?view=rest-azureml-2025-12-01 and https://learn.microsoft.com/en-us/azure/machine-learning/how-to-manage-rest

### Oracle Cloud Data Science
- Data Science jobs and notebook sessions are quota-governed by tenancy. GPU quotas may start at zero; default maximum jobs is 1,000 and simultaneous runs depend on core quotas.
- Sources: https://docs.oracle.com/en-us/iaas/Content/data-science/using/overview.htm


### Google Colab Enterprise
- Runtime templates: create/list/get/update/delete; runtimes: create/list/get/start/stop/upgrade/delete.
- Notebook execution jobs: create/list/get/delete; long-running operation get/cancel.
- Compute Engine quota inspection for regional/global GPU, CPU and disk quota.
- Runtime deletion is destructive; stopped runtime disks and other project resources may still bill.

### Google Vertex AI Custom Jobs
- CustomJob create/list/get/cancel/delete with native workerPoolSpecs: machine type, accelerator type/count, TPU topology, disk, replicas, container/Python package task, NFS/Lustre mounts.
- Scheduling: timeout, maxWaitDuration, standard/spot/DWS Flex Start, persistent resource selection.
- Service account, VPC/network, web access/interactive shell, TensorBoard, GCS output directory and labels.
- Quota: Service Usage consumerQuotaMetrics plus Compute Engine regional/global quotas; neither is a remaining GPU-hour counter.

### Lambda Cloud
- Live instance type catalog with per-region capacity, GPU/CPU/RAM/storage specs and cents/hour price.
- Launch with exactly one SSH key, optional image, cloud-init, shared filesystems/mounts, firewall rulesets, tags and workspace.
- List/get/restart/terminate; account/identity/workspace/audit events; SSH keys, images, filesystems and firewall management.
- No stop/suspend or native per-job timeout. Termination destroys local disk; shared filesystem is a separately billed resource.
- Jupyter access token is redacted from ordinary resource responses and exposed only by a dedicated explicit access operation.

### Paperspace
- Machine create/list/get/update/start/stop/restart/delete; auto-shutdown timeout; machine events.
- Machine availability by machine type and region; OS/custom templates; accessors; desktop settings.
- Usage and storage rates are separate; stopped machine storage may continue billing.
- Machine events are not console logs; generic machine log streaming is unsupported by this adapter.

### Docker Engine, SSH VPS and Local PC
- Same Docker adapter supports local Unix socket, Windows named pipe, or remote Docker Engine over SSH.
- Container create/start/list/inspect/stop/restart/remove, logs, stats, exec; image list/pull; named volume create/list/delete.
- CPU, memory, PID and GPU device-request limits; non-root user, read-only rootfs, dropped capabilities, no-new-privileges, no privileged mode, host mounts, host networking or published ports.
- Host capacity uses Docker host totals minus declared running-container reservations; it is not a live load or GPU-hour balance.
- The adapter returns a finite workload deadline; central scheduler must terminate jobs at deadline. Local PC/VPS is unavailable when disconnected or powered off.

### AWS Batch, Azure ML and OCI Data Science
- AWS Batch: submit/describe/list/cancel/terminate, queues, compute environments, job definitions, CloudWatch logs, Service Quotas and Cost Explorer.
- Azure ML: create/update/get/list/cancel/delete jobs; subscription/region usage and VM-family quota.
- OCI: job templates and JobRuns; shapes; tenancy Limits API; job cancellation and deletion. OCI logs require OCI Logging integration.


## Architecture rule: common core + native extensions

Do not reduce all providers to a lowest-common-denominator API. Every adapter exposes:
1. Common lifecycle methods and normalized job states.
2. `capabilities` describing supported operations.
3. `native_options_schema` (JSON Schema or typed model) for provider-only controls.
4. `native_operation(name, args)` only from an allowlisted operation registry.
5. Provider-specific quota, cost and policy metadata.

Dashboard behavior:
- Common controls are rendered consistently.
- Advanced settings panel is generated from the adapter's native schema.
- Unsupported controls are hidden or disabled with a reason, never simulated.
- Destructive actions (delete runtime, destroy instance, delete volume) require confirmation and show data-loss/cost consequences.
- Every operation is audited with actor, provider, resource, idempotency key, result and timestamp.

## Setup state

Provider API keys, Google OAuth/IAM, AWS roles, Azure service principals and OCI identities must be connected by the account owner. This PR does not invent credentials or connect accounts. After credentials are configured, run provider-specific read-only diagnostics first, then lifecycle smoke tests against explicitly approved test resources.