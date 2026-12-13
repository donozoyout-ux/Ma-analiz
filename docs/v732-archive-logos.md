# V7.3.2 — Archive recovery and identification media

## Safety
This candidate does not activate a new archive, modify the signed prediction or
change the scheduler. No provider calls, R2 mutations, SQL or paid services
are needed for the audit. The public API remains scoped to selected matches.

## Team logos
The Bzzoiro image reference (https://sports.bzzoiro.com/docs/static-data/) documents
the unauthenticated team image URL by provider ID. License v4 section 6
(https://sports.bzzoiro.com/docs/api-license/) limits use to identification
within the app; third party owners retain rights. No logo is stored in R2 or
bundled into Git. Selected verified V72 profiles may include an identification
URL. Client badges only load the exact documented HTTPS host and numeric team
path, with no referrer and initials when unavailable. No guess by team name.
A real logo visual review is still required; no commercial/promotional reuse.

## Local historical audit
Use the existing validated V721 package and V517 evidence manifest, not a
random newest file. From the backend directory of a local checkout containing
this candidate, with the existing recovered files available:

    python -m app.jobs.v732_archive_audit --package "<v721-rc>" --history-manifest "<verified v517 manifest SHA.json>" --history-root "<v517 partition root>"

The package root must contain v72/bzzoiro/ and the pinned manifest.
The history manifest filename must be its SHA-256 and each referenced
Parquet receipt must be within the given history root. Existing receipt paths
are resolved relative to the invocation working directory; preserve the
original layout. The audit reads the full 6,339 current package and the
historical manifest without any writes. It reports exact ordered provider-ID
and score overlaps, identity review, duplicates, conflicts, unmatched
candidates, and per-cup missing technical fields and observation timestamps.
An unmatched candidate is NOT certified new. Historical names without proven
provider IDs remain under review. Current target remains 50,000 certified
unique matches; no number is added until independent evidence and license
checks, deduplication and separate release approval succeed.

For old evidence recovery, see docs/v514-history.md, docs/v515-archive.md,
docs/v517-evidence.md and docs/v518-technical.md. Use existing local artifacts
rather than re-downloading. No new API collection until account-wide quota and
daily automation headroom are measured; the local 6,500 limit is not an
independent provider allowance. Prioritize UEFA missing corners and first-half
corners, with separately observed timestamps. Do not enable a production
writer or replace the current manifest. No release is authorized by this audit.
