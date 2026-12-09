# V5.13 isolated reconciliation
Run from backend: python -m app.jobs.v513_reconcile --reconcile --allow-r2-read
Use read-only R2 credentials. Without --allow-r2-read, local comparison only.
Reads V5.12 complete manifests, verifies their content hashes, reparses pinned OpenFootball raw blobs, verifies Parquet byte hashes and row equality; validates all nine pinned V5.10 inputs. If complete manifests disagree, select explicitly with --open-manifest / --bzz-manifest.
R2 inventory uses bounded GET/list and existing object-hash checks; not full manifest provenance certification. No writes to R2/SQL/Render. Outputs local partitions, quarantine and manifest; raw evidence remains untouched.
Exact normalized names and existing reviewed IDs only; learns exact Bzzoiro names from explicit IDs. Different dates across sources and conflicting scores/technical values held for review. No fuzzy merging; unmatched aliases may remain duplicates. Candidate new-to-R2 counts are not guaranteed net-new. Scores not independently verified; no production promotion. No source licence extension implied.
