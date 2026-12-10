# Architecture

## Control plane and compute plane

The web dashboard is a control plane, not a Kaggle notebook itself.

- **Web app:** responsive UI and PWA shell.
- **API:** authentication boundary, provider configuration, diagnostics, job lifecycle.
- **Scheduler:** persistent desired state and bounded retries; never retries around provider quotas.
- **Kaggle adapter:** isolated integration layer. It must expose only operations verified against current official Kaggle interfaces.
- **Worker execution:** notebooks execute bounded jobs; outputs and metadata are persisted outside the ephemeral runtime when configured.

## Availability model

The dashboard/API and a Kaggle compute session have different availability. Kaggle sessions can expire, be unavailable, or hit quotas. The UI must show these states honestly. Do not advertise Kaggle as a 24/7 service host.

## Phase 1 boundaries

Start with diagnostics and capability discovery. Add mutating session operations only after API behavior, authentication, and terms have been verified. No browser automation to bypass restrictions.
