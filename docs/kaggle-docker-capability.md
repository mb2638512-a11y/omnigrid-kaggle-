# Kaggle Docker capability verification

## Purpose

This is the first gate before designing a Docker-backed workspace/hosting layer
around Kaggle compute. It checks what the Kaggle notebook runtime actually
exposes. It does not assume that installing the Docker CLI means a Docker daemon
is available.

## Run the probe

1. In OMNIGRID, register `docker-capability-probe` as a reviewed private Kaggle
   diagnostic template.
2. Run it as a CPU notebook through the existing Kaggle provider adapter.
3. Download the notebook output and inspect
   `omnigrid-docker-capabilities.json`.
4. Save the report with the Kaggle kernel reference, timestamp, and provider
   account reference in the OMNIGRID audit history.

The probe is intentionally non-invasive. It does not install packages, start a
daemon, use sudo, request privileged mode, change mounts, or pull images. If
`busybox:1.36` is already cached and the daemon is reachable, it attempts one
small container with no network, no host mounts, strict memory/CPU/PID limits,
and automatic removal.

## Verdict interpretation

- `docker_cli_not_found`: Docker CLI is absent.
- `docker_daemon_unavailable_or_unverified`: CLI absent or daemon API not
  reachable/healthy.
- `daemon_reachable_but_container_execution_not_verified`: daemon responds,
  but a safe container could not be run (for example, the test image was not
  already cached).
- `constrained_container_execution_verified`: the narrow test container ran.
  This is evidence of container execution only, not proof of a production
  multi-tenant hosting environment.

## Production gate

Do not enable user project containers based only on a successful smoke test.
Before a production decision, separately verify:
- repeatability across fresh Kaggle sessions and CPU/GPU notebook types;
- allowed privilege and namespace behavior under Kaggle's current terms;
- persistent volume and artifact behavior across session termination;
- network ingress/egress and whether users can reach hosted services;
- resource ceilings, process isolation, cleanup and abuse controls;
- provider terms, quotas and account-level restrictions.

If Kaggle does not expose a supported Docker daemon, do not attempt to hide a
daemon or bypass provider restrictions. Keep Docker execution on an explicitly
supported Docker host and use Kaggle for approved notebook workloads. The same
OMNIGRID workspace API can schedule both backends without exposing provider
internals in the user interface.

## Security

The probe does not accept user-supplied shell commands, notebook code, image
names, Docker flags, or host paths. The test image and arguments are fixed.
Never expose a Docker socket to the LLM or a customer workspace.
