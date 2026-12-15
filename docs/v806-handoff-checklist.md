# Production cloud handoff — gates

Status: no production writer enabled by this PR.

The existing signed production release is the baseline, not a replacement for
the Windows producer's checkpoint. Public GitHub repositories must not contain
raw provider payloads, state checkpoints, private signing material or credentials.

## Operator evidence (read only)
- Confirm the actual MacAnaliz-Local-Daily scheduled task and its state directory.
- Use the existing read-only profile; do not print or export any secret value.
- Run app.jobs.v805_handoff_preflight with the actual state path and configured
  daily limit (<=6000). Capture only its aggregate JSON. Do not stop the task yet.
- Identify the current signer by verifying its public key equals the existing
  MA_ANALIZ_INDEX_PUBLIC_KEY. Never include private bytes in the report.
- Account for out-of-band diagnostic GETs in addition to local quota reservations.
  A signed-release quota snapshot is not sufficient evidence of remaining quota.
- A successful preflight is not permission to publish.

## Cutover gates
- Obtain a fresh, consistent checkpoint and quota while the local writer is
  demonstrably stopped. An operator must prove single ownership. Never infer
  termination from a missing heartbeat.
- Preserve all frozen predictions, analyses, settlements, outcomes and final
  scores. Compare with the latest signed release before any conditional PUT.
- Require a separately scoped, secure state store and signer configuration;
  test create-only semantics and signed readback in isolation.
- Measure operation/storage growth against the actual free-tier allowance.
- Enable a bounded cloud run only after the live implementation, independent
  verification, a rollback/ownership protocol and explicit write authorization.
- All experimental forecasts retain publishable=false. Do not send selections
  to a group unless separate publication/source eligibility is established.
