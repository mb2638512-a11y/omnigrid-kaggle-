# Provider connections and credential vault

## Scope and security boundary

This branch adds a server-side encrypted credential vault and read-only connection diagnostics. It is a **single-installation admin vault**, protected by the existing installation-wide API bearer token. It is not a multi-tenant credential product. Do not expose these endpoints to arbitrary public users until user/tenant identity, per-connection authorization, rate limiting, audit review and secret rotation are implemented.

Credentials are encrypted with Fernet before database persistence. Plaintext credentials are accepted only in the TLS-protected connection request body, used in memory to create the adapter, and never returned by any API response. Provider credentials must never be placed in job payloads, URLs, browser storage, Git commits, error logs or analytics.

## Required environment

1. Set OMNIGRID_API_ACCESS_TOKEN to a long random admin bearer token in production.
2. Generate a Fernet key:

       python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"

3. Set the output as OMNIGRID_CREDENTIAL_ENCRYPTION_KEY.
4. Back up this key securely. Losing it makes stored provider credentials undecryptable. Rotating it requires a dedicated re-encryption migration; do not replace it casually.
5. Use HTTPS in production. Encrypt database backups and restrict database access.

## API

All endpoints are under /api/v1/providers and use the installation API bearer token in production.

- GET /api/v1/providers — registered provider IDs and connection metadata.
- GET /api/v1/providers/{provider_id}/connections — list connection labels/status, never secrets.
- POST /api/v1/providers/{provider_id}/connections — encrypt and store credentials. Body:

      {
        "account_label": "My Kaggle account",
        "credentials": {
          "api_token": "USER_SECRET",
          "username": "KAGGLE_USERNAME"
        }
      }

- POST /api/v1/providers/{provider_id}/connections/{connection_id}/test — run a read-only provider diagnostic, report capabilities, capacity and quota snapshots.
- GET /api/v1/providers/{provider_id}/connections/{connection_id}/quota?resource=gpu — read the provider quota snapshot.
- GET /api/v1/providers/{provider_id}/connections/{connection_id}/capacity — discover live capacity/marketplace offers where supported.
- DELETE /api/v1/providers/{provider_id}/connections/{connection_id} — revoke and delete the stored encrypted credentials.

The credentials JSON object is limited to 16 KiB. A successful connection test does not create, start or rent compute.

## Credential fields

| Provider ID | Required credential fields |
|---|---|
| kaggle | api_token, username |
| google_colab | access_token |
| colab_enterprise | access_token, project_id, region |
| huggingface_jobs | token |
| runpod | api_key |
| vast_ai | api_key |
| modal | token_id, token_secret |
| aws_batch | region; optional IAM access keys or use host IAM role |
| azure_ml | access_token, subscription_id, resource_group, workspace_name, region |
| oci | compartment_id; either config with region/key_file, or auth_mode=api_key with tenancy, user, fingerprint, private_key_content, region and optional pass_phrase; alternatively auth_mode=instance_principal or resource_principal on a correctly configured OCI host |
| vertex_ai | access_token, project_id, region |
| lambda_cloud | api_key |
| paperspace | api_token |
| docker | docker_host and optionally allowed_images |
| ssh_vps | docker_host using a supported SSH Docker endpoint and allowed_images |
| local_pc | allowed_images; docker_host is optional and defaults to the local Docker environment (Unix socket or Windows named pipe) |

Provider SDKs may require additional optional values such as a region, workspace, app name, compartment, SSH key, or API version. The adapter's credential constructor is authoritative; use the test endpoint to verify a connection.

## Current limitations

- The credential vault is installation-wide, not per-user or multi-tenant.
- The dashboard does not yet include provider connection forms; use the API endpoints.
- The automatic scheduler still dispatches only reviewed Kaggle CPU/GPU/TPU templates. Other adapters are available for diagnostics and controlled operations but are not yet automatic scheduler backends.
- Provider credentials are not shared across users or pooled to bypass limits.
- Some provider quota APIs expose only concurrency/resource limits, not GPU-hour balances. Unknown is preserved as unknown.
- Some providers have no native stop or cancellation operation; the adapter documents this rather than pretending it exists.
- Paid compute remains opt-in and requires a user-approved estimate and budget ceiling. Provider charges outside the estimate (e.g. persistent storage, network egress, snapshots) must be included separately.