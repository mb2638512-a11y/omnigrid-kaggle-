# Kaggle integration plan

## Credential handling

Use a server-side secret only. Never place Kaggle tokens in browser JavaScript, local storage, URLs, logs, or committed files. Support environment-based configuration for development and an encrypted secret store for deployments.

## Verification-first adapter

The adapter should report:
- whether credentials are configured;
- whether authentication succeeds;
- which documented operations are available;
- whether a capability is unsupported or unverified;
- last successful diagnostic time.

Do not infer remaining accelerator quota if Kaggle does not expose it through a supported interface. Display "unknown" rather than inventing a number.

## Session and notebook lifecycle

Before implementing create/start/stop operations, verify the current official Kaggle API/CLI supports the exact operation. Keep operations idempotent where possible, record request IDs, and maintain an audit trail. Respect session limits, quotas, account controls, and Kaggle terms.

## Failure behavior

- distinguish authentication errors, quota exhaustion, provider unavailability, and application bugs;
- use bounded exponential backoff for transient errors only;
- do not retry quota or policy errors;
- persist job state and outputs outside ephemeral notebook storage when permitted.
