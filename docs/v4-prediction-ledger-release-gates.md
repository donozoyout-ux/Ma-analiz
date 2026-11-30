# V4 prediction ledger release gates

V4 extends PR #71's publication and evidence tables. The active Alembic chain is
0010 → 0011 → 0012 → 0013. The old V3 migration sketch remains outside the active
chain for reference. An upgrade installs no credentials and copies no V3 records.

## Independent evidence

The writer service must authenticate using a dedicated PostgreSQL login with
`ma_ledger_writer`. The call to `prediction_bundle_v4.record` defaults off. It
requires an independently signed exact kickoff and loads verified R2 itself. It
uses the database clock and one transaction to store the model output, the R2
match identities, source observations and time cutoff. An idempotency retry can
replay an exact intent. A correction appends a new version before kickoff.

Use distinct transport and verifier identities. A `ma_ledger_verifier` login
accepts the signed receipt of an independent audience observer only while the
match is still in the future. A separate `ma_ledger_result_verifier` login accepts
a subsequent independently signed normal-time result from at least two approved
organizations. Absent or conflicting evidence leaves the record pending or
unverified. To withdraw a previously verified result, append a signed disputed,
retracted, cancelled or postponed result. Do not overwrite an event.

The internal `published_at` column retained from PR #71 is the intent clock.
The V4 public view uses the independent delivery observation as publication
time. The public API rechecks the kickoff and delivery signatures, content
digest and time ordering, plus the latest result signature and source policy.
It only computes performance for verified deliveries with a verified final
score. A new unpublished revision does not remove a prior verified delivery.

## Controlled Render rollout

1. Validate migration upgrade and empty rollback on isolated PostgreSQL. Rehearse
   backup and recovery before production migration approval. The normal rollback
   refuses to drop a nonempty ledger or assigned roles.
2. Have the DBA approve cluster role creation and audit public schema privileges.
   Keep migration owner, reader, recorder, delivery verifier and result verifier
   identities separate. Provision no permissions through the web application.
3. With separate approval, migrate production before deploying the new build,
   since operational readiness checks the Alembic head. Verify old V3 routes and
   public health before enabling any V4 integration.
4. Enable the optional read side with `PREDICTION_LEDGER_READER_URL` and
   `PREDICTION_LEDGER_TRUST`. The first must be a least-privilege PostgreSQL
   login. The latter is a JSON array of trust entries with `kind`, `authority`,
   `key_id` and base64 raw Ed25519 `public_key`. Delivery entries require
   `audience`. Result entries require `sources` triples of source name,
   organization and permission reference. Use distinct authorities and keys for
   KICKOFF, DELIVERY and RESULT. No private keys belong in the web workload.
5. Keep recording and both verification operations off until exact kickoff,
   independently observed delivery and licensed result adapters are reviewed.
   Conduct an approved one-match rehearsal and verify publicly visible proof
   plus the final metrics. Date-only fixtures remain ineligible for publication.

This branch does not migrate production, publish predictions, write to R2 or
trigger a deploy. With the read side unconfigured, performance is NOT_EVALUABLE.
