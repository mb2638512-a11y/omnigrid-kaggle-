# Approved Kaggle templates

Each child folder is a server-side reviewed template. A job may reference a folder name as payload.template_id; users cannot upload executable source through the job API.

## Template contract

- Include kernel-metadata.json and its declared code_file.
- Keep the template source reviewed and committed by the platform operator.
- The adapter forces the kernel private and rewrites the owner/kernel slug per execution attempt.
- The adapter injects omnigrid-job.json beside the source. It contains schema_version, job_id, resource, max_runtime_minutes, max_cost_usd, checkpoint_uri, template_id, JSON parameters and output_prefix.
- Templates should read omnigrid-job.json as data. Never eval/exec fields from parameters.
- If a job includes checkpoint_uri, the adapter provides a short-lived checkpoint_download_url only when the reviewed template metadata explicitly enables internet access. Treat this URL as a secret and never print it or save it into outputs.
- Write output files to /kaggle/working so the official Kaggle kernels output command can collect them.
- Do not embed Kaggle credentials, S3 secrets or API tokens in a template.
- Internet access remains controlled by the reviewed template metadata; the example disables it.

The example-gpu template only checks whether a GPU is visible and writes a small JSON output. It is a smoke-test template, not an AI training workload. Running it still consumes the account's GPU quota, so it is not submitted automatically.
