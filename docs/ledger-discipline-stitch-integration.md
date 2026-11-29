# Ledger, R2 statistics and macanalizi design integration

Draft PR: https://github.com/donozoyout-ux/Ma-analiz/pull/77

## Preserved input commits

| Input | SHA |
| --- | --- |
| main | `ccfa5f2ad81cc6ec75eb8a2f14ad002e296bc631` |
| PR #71 | `e4353edb0dd343b5d9e7b29649f330b4fc204276` |
| PR #72 | `31b8d9da5341f016ffc72358984c6743d514fd70` |
| PR #74 | `377e1ade7fb9d48b5ef24be017ba2ffaba6d4f46` |

These branches were integrated into `codex/ledger-discipline-integration`; no source PR or main was merged on GitHub. PR #72's fixture-clock fix is included once through its commit history.

## Migration graph

```text
0010_active_statistics
  ├─ 0011_prediction_ledger ─ 0012_prediction_evidence ─┐
  └─ 0011_historical_discipline ───────────────────────┤
                                           0013_ledger_discipline_merge
```

The merge revision changes version metadata only. Both original schema chains remain intact. Empty downgrade to 0010 is tested; populated evidence/statistics refuse downgrade. A table lock closes the historical-table check/drop race. Migration ownership remains a privileged deployment responsibility, separate from ledger application roles.

Historical rows remain independent of expiring active matches. The writer checks the configured target name/bucket and the actual database identity, required tables and single Alembic head. A VERIFIED receipt must match the exact recomputed Parquet bytes before indexing. SHA-256/readback failure leaves statistics unindexed; replay reuses an identical immutable object. Old observations are not silently edited or deleted.

## Design reference and visible brand

The supplied Stitch ZIP contains 12 HTML references: six desktop/mobile pairs. All were rendered and inspected as visual references; sample scores, odds, model percentages and combinations were not copied into production UI data.

The latest user request applies the charcoal/mint direction to the existing application: background `#0A0E13`, cards `#181C21`, mint `#4EDEA3`, dark green `#003824`, amber and rose data accents. Rectangular cards, smaller corners, compact KPI tiles, aligned controls/tables and five mobile shortcuts use the shared theme. The visible name and document title are `macanalizi`; the original local SVG logo combines a football and a bar chart and is also the favicon. Fonts remain local.

| Reference pair | Implemented comparison |
| --- | --- |
| General overview, desktop/mobile | Compact KPI cards, mint actions, rectangular insight cards, daily results chart; missing results show an empty state. |
| Match center, desktop/mobile | Source bulletin table becomes stacked records on narrow screens; league/date/team/status filters preserved. |
| AI predictions, desktop/mobile | Shared surfaces and navigation; existing auditable record table retained instead of reference odds/recommendations without evidence. |
| Statistics, desktop/mobile | KPI grid, daily result bars, team form and separate corner/card panel; missing metrics stay null. |
| Archive, desktop/mobile | Existing SQL/R2 scope and verified archive links retained; compact cards, filters and table option. |
| Match detail, desktop/mobile | Real UUID routes, score panel, provenance and unavailable statistics/odds states in the dark theme. |

This is a reference-based adaptation, not a pixel-identical copy. Reference-only betting combinations and unsupported model signals are intentionally absent. Mobile management remains in the expandable menu; the five common destinations have bottom shortcuts. One main landmark, visible focus, Escape focus return, reduced motion and touch tilt suppression remain supported.

Screenshots use clearly labelled synthetic fixtures intercepted inside a local browser. They are not evidence of production data coverage. No production API was used for browser validation.

## Validation and repaired failures

- Local sanitized backend regression: **974 passed, 21 skipped**. Live-provider, migration-backup and opt-in database tests are excluded/skipped in that suite; real database tests run in the dedicated isolated jobs.
- PostgreSQL 16 and 18: **92 passed each**, both migration parent paths, empty rollback, populated downgrade refusal, R2 simulation, cross-feature retention and two-cluster restore verification. [CI evidence](https://github.com/donozoyout-ux/Ma-analiz/actions/runs/46244862433).
- Restored row hashes, immutable triggers, function owners/search paths, role ACLs and a restricted login are checked. Historical statistics are included in the backup snapshot using their `source_key` primary key.
- Frontend unit tests, TypeScript and production build run locally and in CI. Browser validation covers 360/390/768/1280/1440 px, empty/error/loading states, filtering, real-ID links, SQL/R2 provenance, keyboard interaction and motion preferences.
- The old source-bulletin CI failure came from defaulting an unseen request timestamp to zero while a newly booted runner had less than 60 seconds of monotonic uptime. Tests now use an isolated deterministic clock. No provider/collection logic was changed. The production cold-start cooldown behavior itself remains unchanged.
- A 3 MB test payload expanded into pytest's test ID and exceeded Windows' environment-variable limit. Explicit short IDs preserve the oversized-input test.
- The latest FastAPI uses an included-router wrapper; integration tests now inspect its public OpenAPI paths instead of assuming every internal route object has `.path`.
- Reused DOM cards across query-string tabs could retain tilt. Child-content changes now clear the effect, with a regression test.

## Production gates — still blocked

1. Obtain and review provider permission for automated access, permanent R2 retention and public/commercial reuse. A CLI reference string is an operator attestation, not independent proof of a licence. No permission has been granted in this task.
2. Separately approve the exact source files, hashes, league/season scope and expected bucket. Confirm target SQL identity and privileges without exposing credentials.
3. Take an approved production backup, restore it independently and compare row hashes, roles and migration head before any real migration.
4. Approve and execute migration using a dedicated migration owner, with service writers stopped during schema changes. Do not downgrade populated histories.
5. Rehearse conditional creates, readback/hash/Parquet verification and interruption/replay in a separately approved staging bucket. In-memory simulation is not proof of production R2 permissions.
6. Only after separate upload approval, run the guarded manual import. Validate R2 before SQL indexing and reconcile ArchiveJob receipts. Do not enable automatic scraping, scheduling or deletion as part of this step.
7. Real delivery and result-verification integrations for the prediction ledger still require independent evidence and separate operational approval. Legacy temporary predictions are not backfilled into a fabricated publication history.

No production SQL/R2 access, source collection, upload, migration, deploy or merge was performed. The PR remains Draft.
