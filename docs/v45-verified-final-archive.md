# V4.5 — Verified Bundesliga FINAL archive (offline gate)

**Status: DRAFT / production NO-GO.** PR #132's Frankfurt–Werder Bremen
prematch R2 object is independent of this result-archive workflow. An
immutable prematch snapshot **does not** by itself prove a FINAL score.

## Existing components (reused)

- `app.jobs.bundesliga_pipeline` already supports gated Bundesliga
  OpenLigaDB ingestion, preserves stable SQL match IDs, creates unverified
  single-source FINAL observations, and archives content-addressed Parquet.
  New protection rejects an outdated FINISHED → SCHEDULED provider update.
- `app.storage.archive.archive_partition` supplies immutable keys,
  SHA-256/metadata/row-count readback, and an optional SQLArchiveTracker.
- `app.jobs.retention` remains separate; both delete flags stay false.
- There is **no production connector write**, cron enablement, deployment,
  schema migration, or live PostgreSQL operation in this PR.

## New offline FINAL archive rehearsal

`plan_verified_finals(session, day, verification_receipts=...)` is
**read-only** and requires:

1. Exactly Bundesliga 2026–27 and an Istanbul-local kickoff day.
2. SQL `ActiveMatch.status=FINISHED` and `MatchResult.status=FINAL`
   with nonnegative score, provider result identity, and non-null
   `verified_at` **after** kickoff.
3. An explicit per-match *independent verification receipt* supplied by a
   separately authorized reviewer. It must agree with SQL's match UUID,
   teams, scores, kickoff and verification timestamp. At least **two
   independent providers**, each with distinct source match ID, exact team
   order, FINAL status, HTTPS source URL, permitted licence, observed-at
   after kickoff, and 64-char source checksum must agree.
4. The latest source observation must equal the SQL verification time.
   Missing or contradictory receipt → `INDEPENDENT_SOURCE_PROOF_MISSING`.
5. Optional full-time corners/cards are included only if independently
   permitted and verified. No guessed missing data, odds or handicap.

If any match fails, the plan is `PARTIAL` or
`NO_VERIFIED_FINALS`, and `plan_sha256=None`. This blocks write
rehearsal even for individually eligible rows within a mixed day.

`rehearse_verified_archive(..., approval_sha256=<exact plan>,
verification_receipts=...)` accepts **only** an
`InMemoryObjectStore`. It writes content-addressed
`verified-match-results-v1` Parquet and checks the existing
`archive_partition` receipt plus decoded rows. Duplicate identical
rehearsals reuse the same immutable object. It never creates a live
R2ObjectStore or commits any SQL.

### Running tests

```bash
cd backend
python -m pytest -q tests/test_verified_daily_archive.py tests/test_bundesliga_ingestion.py
```

The PR-specific GitHub Actions job runs these two test modules without
any production credential or write gate.

## Next production gates

- Validate actual Render PostgreSQL schema and connection using *read-only*
  credentials, without changing `DATABASE_URL` or running migration.
- Verify Frankfurt–Werder Bremen **after** the real match concludes,
  independently confirm the score and collect permitted source receipts.
  Neither source confirmation nor FINAL result is asserted in this PR.
- Verify real technical/statistics/odds provider contracts and licences;
  unavailable fields remain unavailable.
- Review reader compatibility, archive provenance, manifest/recovery plan,
  idempotent SQL transactions, and dry-run daily scheduling.
- Require a separate explicit approval for any production database ingest,
  R2 FINAL result PUT, worker enablement, retention policy or deployment.

## Permanent vs operational data

`ArchiveJob` and other permanent audit records must not be deleted.
Operational SQL rows stay intact until end-to-end R2 readback, provenance,
reader coverage, restore drill and documented retention policy have
all passed. Do not enable either delete gate during this phase.


## V4.5 günlük durum denetçisi (salt okunur)

`app.jobs.v45_daily_readiness` mevcut PostgreSQL verisini İstanbul takvim günü ile sınırlar. Üretime bağlanan bağımsız salt-okunur veritabanı bağlantısı **yalnız operatörün güvenli ortamında** verilmelidir. Normal `DATABASE_URL` veya genel production servis konfigürasyonunu otomatik kullanmaz:

```bash
# URL'yi komut satırına, PR'a veya loglara yazmayın. Güvenli yerel
# süreç tarafından V45_READ_DATABASE_URL ortam değişkeni tanımlanmalıdır.
python -m app.jobs.v45_daily_readiness --day 2026-12-05 --provider-match-id 83259
```

Güvenli URL eksikse `READ_ONLY_DATABASE_URL_REQUIRED` ile durur. Bağlantıda `storage_session(..., readonly=True)` kullanır. `SCHEDULED` maçları FINAL yapmaz, PostgreSQL `verified_at` alanını ikinci bağımsız kaynak kanıtı saymaz, istatistik üretmez. Rapor alanları: `sql_writes=0`, `r2_put=NOT_RUN`, `cron=NOT_ENABLED`, `delete=NOT_RUN`.

Gerçek Render Postgres'e 5 Aralık 2026 tarihinde salt-okunur sorgu uygulandı: `active_matches=18`, `match_results=12`, `active_statistics=0`, `archive_jobs=35`; OpenLigaDB `83259` için SQL `SCHEDULED`, skor NULL, sonuç kaydı yok. Bu rapor bir anlık gözlemdir; zaman ilerlediğinde canlı kaynaklar ayrı doğrulanmalıdır. Yazma ve otomatik toplama yetkisi verilmedi.
