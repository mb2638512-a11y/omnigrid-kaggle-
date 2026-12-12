# Executable provider adapter status

Snapshot: 2026-12-12.

## Implemented adapter modules in this branch

| Provider | Module | Implemented control surface | Not yet connected / limitations |
|---|---|---|---|
| Kaggle | `providers/kaggle_cli.py` | Official CLI notebook push/update/no-run, status, logs, files, pull, output download, delete, weekly GPU/TPU quota | Requires API token and username. No supported CLI stop/cancel; notebook secrets must be added in Kaggle UI. Quota is weekly/account-wide and demand-based; no public real-time accelerator availability API. |
| Lambda Cloud | `providers/lambda_cloud.py` | Instance-type/region capacity and live cents/hour pricing; launch/list/get/restart/terminate; SSH keys, images, filesystems, firewall rulesets, account/identity/workspaces/audit; Jupyter access with token redaction | Requires exactly one existing SSH key. No stop/suspend or native timeout; scheduler must terminate at deadline. Filesystem charges are separate. |
| Colab Enterprise | `providers/colab_enterprise.py` | Vertex AI REST runtime template create/list/get/delete; runtime create/list/get/start/stop/upgrade/delete; notebook execution job create/list/get/delete; Compute Engine regional and global GPU quota usage | Requires Google Cloud OAuth token, project, region, billing and IAM. Uses GCP paid resources; quotas are project/region scoped. Runtime deletion is destructive; stop retains disk-related costs. |
| Google Colab | `providers/colab_mcp.py` | Official MCP runtime specs, list/create/get/delete runtime, subscription tier, list/create/delete sessions, execute code with resumable execution IDs, runtime file upload/download, directory creation and chunked uploads | Needs user OAuth token and API authorization. No generic job logs or universal quota snapshot. Runtime delete destroys files/sessions. |
| Hugging Face Jobs | `providers/huggingface.py` | Official SDK job submit, hardware availability and per-minute rates, list/inspect, logs, metrics, cancel, rerun, exposed-port and label updates; scheduled job create/inspect/suspend/resume/delete/trigger; native options include timeout, scheduling timeout, attempts, env/secrets, volumes, SSH, exposed ports, network groups | Requires user token and positive account credit balance. Cost estimate/remaining credit is not queried; paid jobs require caller-supplied live quote and explicit approval. Artifact download requires explicit HF Bucket volume configuration. |
| RunPod | `providers/runpod.py` | Official published REST OpenAPI Pod list/create/get/update/start/stop/restart/reset/delete; Serverless endpoint list/create/get/update/delete; template list/create; network volume list/get/create/update/delete; container registry auth list/get/create/delete; Pod, endpoint and network-volume billing history | Current published OpenAPI uses REST v1; vendor announced v2 public beta separately. Hardware catalog and account quota snapshot are not exposed by this adapter. Compute/storage-changing operations require a live cost quote, user approval and hard budget. |
| Docker / SSH VPS / local PC | `providers/docker_engine.py` | Docker Engine containers create/start/list/inspect/stop/restart/remove; logs/stats/exec; named volumes; host CPU/RAM discovery and reserved-capacity estimate; Docker over SSH or local socket/npipe | Requires Docker Engine installed and reachable. Images must be allowlisted. No host mounts, host network, published ports, privileged mode or root containers. Workload deadline is returned for scheduler enforcement; Docker itself has no universal per-container timeout. |
| Paperspace | `providers/paperspace.py` | Machine create/list/get/update/start/stop/restart/delete; event history; machine-type/region availability; OS/custom templates; accessors; desktop settings; auto-shutdown | Requires API token and a machine template/type available in the selected region. Machine API reports usageRate and storageRate; stopped machines may still incur storage charges. Account-wide GPU-hour quota is not exposed. |
| OCI Data Science | `providers/oci.py` | Official OCI SDK job template create/get/list/delete; job-run create/get/list/cancel/delete; job-shape discovery; Limits service list/definitions/values/resource availability; log configuration metadata | Requires compartment, OCI config or resource principal signer, and a preconfigured job or full native job details. Job logs need OCI Logging integration. Shape availability is not quota or guaranteed capacity. |
| Vertex AI | `providers/vertex_ai.py` | CustomJob create/list/get/cancel/delete; worker pools, machine/accelerator/TPU configuration, persistent resources, spot/DWS Flex Start scheduling, web access, GCS outputs; Service Usage and Compute Engine quota discovery | Requires OAuth and Vertex AI/Service Usage IAM permissions. CustomJob timeout defaults to 7 days; OMNIGRID sets an explicit finite timeout. Full logs require Cloud Logging. |
| Azure ML | `providers/azure_ml.py` | ARM REST Jobs API create/update/get/list/cancel/delete; subscription/region usage and quota discovery; output/service endpoint metadata | Uses short-lived user-authorized Entra access token; no generic job log stream; requires existing workspace/compute or serverless resource configuration and approved cost estimate. |
| AWS Batch | `providers/aws_batch.py` | Boto3 job submit/list/describe/cancel/terminate; queue, compute-environment and job-definition discovery; Service Quotas; CloudWatch logs; Cost Explorer reports | Requires existing job queues and definitions, IAM permissions and user-approved spend estimates. S3 artifacts remain job-definition-specific. No universal GPU-hour quota. |
| Modal | `providers/modal.py` | Official Python SDK Sandbox create/list/get/poll/wait/terminate/exec, GPU/CPU/memory/cloud/region/runtime, named Volumes, registry Secrets, filesystem snapshots, tunnels/connect tokens, logs, workspace billing rates/reports | Uses Sandboxes, not Modal Functions autoscaling. A separate Functions adapter is needed for function pools, autoscaling and per-function concurrency. No universal remaining GPU-hour quota. Requires Modal API token pair and a live cost quote for provisioning. |
| Vast.ai | `providers/vast_ai.py` | Official REST API offer search and normalization, instance list/create/update/destroy, plus official Python SDK start/stop | Requires live offer quote and user-approved spend. No verified generic stop/cancel or logs mapping. No universal GPU-hour quota. |

### Lambda Cloud GPU Instances
- `GET /instance-types` returns each instance type's vCPU, RAM, local storage, GPU count/type, price in cents/hour, and regions with capacity available. The scheduler checks this immediately before launch and calculates compute-only cost from the live hourly price.
- Launch requires exactly one existing SSH key, a region and instance type. The adapter validates SSH keys, image availability, filesystem region/mount paths, firewall rulesets, hostname, tags and the 1MB cloud-init user-data limit before launch.
- Instance states include booting, active, unhealthy, terminated, terminating and preempted. Supported controls are launch, list, get, restart and terminate. There is no stop/suspend API; terminate destroys local instance disk. Workload deadlines therefore require scheduler-driven termination.
- Shared filesystems are separate persistent resources. The adapter supports list/create/delete; storage cost is separate from instance compute and must be included in user estimates. Jupyter tokens are redacted from normal responses and only returned by an explicit access request.
- API quota-exceeded and rate-limited errors are surfaced; the API does not expose a universal GPU-hour balance. Official docs: https://docs.lambda.com/api/cloud

### Paperspace Machines
- Machine types are template-scoped: list OS/custom templates, inspect `availableMachineTypes`, then call `/machine-availability?machineType=...&region=...` before create.
- Create requires machineType, templateId, region, diskSize and name. OMNIGRID forces `startOnCreate`, enables auto-shutdown and maps the workload deadline to `autoShutdownTimeout` in hours.
- Lifecycle includes list/get/update/start/stop/restart/delete. Machine events expose asynchronous operation states. Starting/restarting and resource-changing updates require spend approval.
- Machine responses expose `usageRate` and `storageRate`; stopping compute does not necessarily stop storage billing. Delete and storage/snapshot cleanup are separate operations.
- Official docs: https://docs.digitalocean.com/reference/paperspace/api-reference/machine/ and https://docs.digitalocean.com/reference/paperspace/api-reference/machine-types/ and https://docs.digitalocean.com/reference/paperspace/api-reference/os-templates/

### Oracle Cloud Infrastructure Data Science
- OCI separates a reusable Job template from a JobRun. OMNIGRID creates a run from an existing Job OCID or can create the template first from native CreateJobDetails.
- Job runs support get/list and cancellation only while IN_PROGRESS. Job templates and runs have separately confirmed delete operations.
- Job shapes are discoverable per compartment, but listing a shape does not guarantee placement capacity. The adapter also calls OCI Limits APIs (`list_limit_services`, `list_limit_definitions`, `list_limit_values`, `get_resource_availability`) so it can read real tenancy/compartment limits where OCI exposes them. Some limits return 404 for unsupported availability queries; retain listed limit values rather than inventing zero.
- GPU shapes may require quota requests; default simultaneous runs depend on regional/compartment core quotas.
- Job log configuration and storage mount details are returned; log retrieval requires the OCI Logging service integration and configured log group.
- Official docs: https://docs.oracle.com/en-us/iaas/tools/python/latest/api/data_science/client/oci.data_science.DataScienceClient.html and https://docs.oracle.com/en-us/iaas/tools/python/latest/api/limits/client/oci.limits.LimitsClient.html

### Google Vertex AI Custom Jobs
- CustomJob worker pools support machine type, accelerator type/count, TPU topology, disk spec, container or Python package tasks, NFS/Lustre mounts, persistent resources, service account, VPC, spot/DWS Flex Start scheduling, web shell and GCS output directory.
- Vertex AI CustomJob scheduling timeout defaults to 7 days; OMNIGRID always sets an explicit finite timeout from the job deadline. DWS Flex Start `maxWaitDuration` defaults to 24 hours and is preserved if supplied.
- Quota discovery combines Vertex AI Service Usage `consumerQuotaMetrics` (effective limits and dimensions) with Compute Engine regional/global GPU quotas. These are quota limits, not GPU-hour balances or placement guarantees.
- Cancellation is asynchronous best-effort; poll CustomJob state to confirm. Delete is separate and confirmation-gated.
- Official docs: https://docs.cloud.google.com/gemini-enterprise-agent-platform/reference/rest/v1/projects.locations.customJobs and https://docs.cloud.google.com/service-usage/docs/reference/rest/v1beta1/services.consumerQuotaMetrics/list

### Azure Machine Learning
- Uses Jobs REST API version 2025-12-01; creates jobs with an idempotent PUT resource name and cancels asynchronously.
- Command jobs receive an ISO-8601 timeout; Azure ML documented run maximum is 30 days. Dedicated GPU VM families can start at zero quota.
- Usage discovery uses the MachineLearningServices regional usages endpoint and reports vCPU/VM-family counts; those are not GPU-hour credits and quota is not a capacity guarantee.
- Job logs and artifacts are workspace/storage/service-specific; adapter returns output and service metadata instead of inventing a generic log endpoint.
- Official docs: https://learn.microsoft.com/en-us/rest/api/azureml/jobs?view=rest-azureml-2025-12-01 and https://learn.microsoft.com/en-us/rest/api/azureml/usages/list?view=rest-azureml-2026-03-01

### AWS Batch
- The adapter submits jobs to existing queues and definitions; it does not create IAM roles, VPCs, subnets, security groups, queues or compute environments automatically.
- EC2-backed jobs have no published maximum job timeout; Fargate jobs are limited to 14 days. The adapter always sends an explicit per-attempt timeout from the OMNIGRID job deadline.
- Running/starting jobs are terminated; not-yet-started jobs are cancelled. CloudWatch log group/stream names are read from the job container metadata.
- Service Quotas is the account/region authority; Cost Explorer reports actual historical cost, not a guaranteed pre-launch quote.
- Official docs: https://docs.aws.amazon.com/batch/latest/userguide/job_timeouts.html and https://docs.aws.amazon.com/batch/latest/userguide/service_limits.html

### Docker, SSH VPS and local PC workers
- All three provider IDs use the same Docker Engine adapter. A local PC can use Docker Desktop named pipe or Linux socket; a VPS can use a remote Docker daemon over SSH (`ssh://user@host`) using the host's SSH config and known-hosts verification.
- Docker Engine must already be installed and running. The adapter does not install Docker or expose the raw Docker socket to the public internet.
- Default images are allowlisted; custom images must be added to the user's provider allowlist. Workloads run non-root with a read-only root filesystem, dropped capabilities, no-new-privileges, PID and CPU/RAM limits, isolated networking by default, and named-volume-only mounts.
- Host CPU/RAM capacity is estimated from host totals minus container reservations; it is not a real-time CPU-load or GPU-availability guarantee. GPU support depends on Docker host runtime/device plugin.
- The adapter reports a finite job deadline; the central scheduler must stop the container at that deadline because Docker Engine does not natively enforce a generic run timeout.
- A powered-off or disconnected PC/VPS is unavailable; there is no background worker heartbeat in this adapter yet.

### Kaggle
- Uses official Kaggle CLI 2.2.5+ with the user's API token supplied only as `KAGGLE_API_TOKEN` to the child process. CLI verbosity is disabled to avoid printing authorization headers.
- Notebook runs support accelerator selection and explicit timeout. The adapter enforces 12 hours for CPU/GPU and 9 hours for TPU; the account's weekly accelerator quota is separate and account-wide.
- Quota is read through `kaggle quota`; JSON is preferred when available, and unknown output remains unknown. The adapter never reads Kaggle's private web endpoints.
- Notebook lifecycle includes push/update, status, logs, files, pull, outputs and user-owned kernel deletion. The official CLI has no stop/cancel command; stop from Kaggle UI only.
- Kaggle notebook Secrets are not attachable through the CLI and must be configured in Kaggle UI.
- Official docs: https://github.com/Kaggle/kaggle-cli/tree/main/docs and https://github.com/Kaggle/kaggle-cli/blob/main/CHANGELOG.md

## Credential boundary

These adapter classes take credentials in their constructors. They do not write tokens to disk, database, logs, GitHub, or environment variables. The provider factory in `providers/registry.py` creates adapters from credential objects supplied by a future tenant-scoped encrypted secret vault.

The current API still uses a temporary single bearer-token gate and has no multi-tenant credential vault. Therefore these adapters are library-level components, not yet available as dashboard buttons or public REST endpoints. Do not pass API keys in job payloads or query strings.

## Provider-specific operating details

### Google Colab Enterprise
- Colab Enterprise is the managed Vertex AI/Agent Platform product, distinct from free/Pro Colab MCP.
- Runtime templates configure machine type, accelerator type/count, disk, idle shutdown (10–1440 minutes), environment, startup script, network and end-user credentials.
- Runtime lifecycle includes create/list/get/start/stop/upgrade/delete. Notebook execution jobs have a separate create/list/delete lifecycle.
- Quota discovery reads Compute Engine regional quotas and global GPU_ALL_REGIONS; project-level GPU quotas must be satisfied in addition to regional accelerator quota.
- Published request quotas include 600 runtime/template resource-management requests per minute and 60 job/long-running-operation requests per minute. One default CPU and one default accelerator runtime are allowed per user/project/region. Imported notebook size is approximately 20MB.
- Official docs: https://docs.cloud.google.com/colab/docs/reference/rest, https://docs.cloud.google.com/colab/docs/quotas, https://docs.cloud.google.com/colab/docs/runtimes

### Google Colab MCP
- Discover eligible specs using `list_runtime_specs` before runtime creation.
- Reuse runtimes; create separate sessions for independent state.
- Calls to a session serialize. Use a new UUID `executionId` per execution. If an execution returns DEADLINE_EXCEEDED/UNAVAILABLE, reattach with the same session and executionId rather than issuing a duplicate.
- `delete_session` aborts its execution and discards kernel state, but leaves files on the runtime.
- `delete_runtime` deletes files and sessions; require explicit user confirmation.
- File transfer uses the short-lived connectionInfo proxy token and URL; refresh via `get_runtime`. Keep each transfer under 50MB, chunk larger files.
- Official docs: https://developers.google.com/colab/api/reference/mcp

### Hugging Face Jobs
- Job timeout defaults to 30 minutes; configure an explicit timeout. Scheduling timeout is separate (5 seconds to 1 day).
- Jobs can inspect status, fetch logs/metrics, cancel, rerun, expose ports, attach volumes, and enable SSH.
- Scheduled jobs support cron schedules, pause/resume, delete and manual trigger. OMNIGRID requires a per-run estimate and maximum monthly run count to bound recurring spend.
- Retry starts from scratch unless the user's workload restores a checkpoint from a mounted bucket.
- Official docs: https://huggingface.co/docs/huggingface_hub/en/guides/jobs

### RunPod
- This adapter follows the currently published REST OpenAPI at https://rest.runpod.io/v1.
- Vendor's REST API v2 is public beta; keep it a separate adapter/version until the official OpenAPI and account tests are pinned.
- Pod stop is reversible and does not equal delete; storage charges may continue. Delete requires explicit confirmation.
- Pod start/restart/update, Serverless endpoint create/update, network volume create/update, and Serverless job invocation require a live cost estimate, explicit approval and a budget ceiling. Pod stop does not delete attached storage. Network-volume delete permanently removes stored data.
- Optional runpodctl 2.10.0+ adds JSON-line Pod logs (container/system/both), Serverless worker logs, endpoint health, job invocation (`--wait` or `--no-wait`) and job status. Serverless invocation input is limited to 10MB by the CLI adapter.
- REST v1 remains the documented resource lifecycle in this adapter; RunPod REST v2 is public beta and must be migrated only after its OpenAPI operations and account behavior are contract-tested.
- Official docs: https://github.com/runpod/docs/blob/main/api-reference/openapi.json

### Modal
- The adapter provisions isolated Modal Sandboxes from registry images; it can select GPU, CPU, RAM, cloud, region, gVisor or VM runtime, ports, environment, Secrets and named Volumes.
- Sandboxes can be reattached by object ID, polled, terminated, executed into, snapshotted and inspected through logs/tunnels. Volume changes must be committed from inside the container to become visible to other workers.
- Modal Sandbox default timeout is 300 seconds; OMNIGRID sends a finite timeout and can set an idle timeout. Concurrency and creation-rate defaults depend on plan: Starter 250 concurrent / 25 creates per second; Team 10,000 concurrent / 500 creates per second; Enterprise is custom. Read the current workspace tier rather than treating these as universal account values.
- Active-resource billing is per second and charges the maximum of requested and actual CPU/memory usage, plus GPU. The Sandbox API supports `(request, limit)` tuples for CPU and memory; this adapter defaults hard limits to the request and permits explicit higher limits. The estimated budget is preflight, not a provider-enforced account spend cap; storage, network and other workspace resources can still add charges, so strict spend ceilings require live billing monitoring and scheduler termination.
- Modal Sandbox execution does not expose a universal GPU quota. Capacity is decided by Modal at scheduling time; use workspace billing rates/reports and explicit budget approvals.
- The VM runtime can support Docker-oriented workloads, but this is a Modal Sandbox runtime, not a general persistent VM host.
- Official docs: https://modal.com/docs/sdk/py/latest/Sandbox, https://modal.com/docs/sdk/py/latest/Client, https://modal.com/docs/sdk/py/latest/Volume
### Vast.ai
- Offer prices and availability are live marketplace data. Re-query at launch.
- Instance start/stop uses the official Python SDK. Instance destroy is destructive; stopped/persistent storage can continue to cost money.
- The create request body is provider-native and must be assembled from a reviewed current offer.
- Official docs: https://vast.ai/developers/api

## Next integration work
1. Add tenant-scoped encrypted credential storage, connection tests, revoke and audit.
2. Add provider API routes/UI for the four adapters with strict operation allowlists.
3. Add live tests only after the account owner connects credentials and approves test resource budgets.
4. Implement Modal, AWS Batch, Azure ML, OCI Data Science, Colab Enterprise, Docker/VPS worker adapters individually.
