# V4 publication ledger: deployment gates

## Current status

This PR adds an **offline consistency validator** for candidate Poisson predictions
and a read-only `GET /api/v1/analysis/v4/ledger-readiness` endpoint. It does
**not** record, publish, sign, deliver, or evaluate any predictions. It does not
connect to PostgreSQL or R2. Until an independently verifiable pre-match
publication and final result evidence chain exists, V3 prediction model
evaluation remains `NOT_EVALUABLE`.

The existing draft PR #71 contains a separate Prediction Ledger foundation,
including database migrations 0011/0012, role separation and signed evidence
validation. Its base is `main`, not the Render service branch
`codex/render-single-service`. **Do not merge PR #71 directly into production**
without reviewing schema compatibility, migration head and privilege policy.

## Release phases

1. Merge and validate the offline gate (this PR). It cannot publish anything.
2. Integrate or adapt PR #71 on a new branch from the latest Render service branch.
   Review 0011/0012 against current 0010 head and V3's staged
   `backend/migrations/controlled/daily_prediction_v3.py`, preventing duplicate
   ledgers or competing migration chains. Test in isolated PostgreSQL with
   migration upgrade/rollback and concurrent idempotency checks.
3. Establish **trusted kickoff times** (a date-only R2 fixture is insufficient).
   Verify the underlying fixture identity and observation timestamps.
4. Install **separate least-privilege writer and verifier roles**, with an
   independent published delivery receipt bound to the immutable prediction
   digest. A request-provided timestamp or self-signed receipt is not proof.
5. Configure separately approved prediction publication transport and trusted
   independent result evidence with revision/conflict protection. Explicit
   enable flags should default OFF. Never auto-publish historical V3 previews.
6. Only after successful audited pre-match publications and settled results,
   expose evaluation metrics on a distinct verified evidence subset.
   Preserve `NOT_EVALUABLE` when that subset is empty.

## Invariants

- `observation_cutoff <= created_at < kickoff_at`, with trusted UTC-aware times.
- All input observation times must be no later than the cutoff.
- Training IDs must be unique and exclude the target match.
- Each model market distribution must contain exactly the expected labels,
  with finite [0, 1] probabilities summing to 1.
- Snapshot SHA-256 is an integrity digest, **not** publication proof.
- Neither V3's experimental prediction cards nor existing odds/P&L have verified
  success metrics until independent evidence exists.

No production SQL migration, R2 write, Render deploy or worker activation is
authorized by this PR.
