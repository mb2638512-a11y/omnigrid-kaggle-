# Security baseline

- Kaggle credentials are server-side secrets only.
- Never commit `kaggle.json`, API tokens, cookies, or private keys.
- Redact secrets from logs and exception traces.
- Require authentication for all non-health API routes before deployment.
- Use secure, HTTP-only, SameSite cookies for browser sessions.
- Add CSRF protection for cookie-authenticated mutations.
- Apply rate limits to credential checks and job actions.
- Record an audit event for every provider mutation.
- Destructive actions require explicit confirmation.
- Paid infrastructure and billing integrations remain disabled unless the owner explicitly enables them.
