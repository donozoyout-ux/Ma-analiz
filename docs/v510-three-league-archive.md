# V5.10 isolated archive expansion
Production NO-GO. Nine partitions, three leagues, 2024-25 through 2026-27.
Authenticated discovery IDs are encoded in SEASONS and rechecked per collection.
Pilot reported 60/60 scores and technical fields, 0/60 explicit regulation proof,
76 requests, 3 JSON files / 44,040 bytes. Verify exact hashes locally before reuse.
No raw archive files have been independently read by the GitHub reviewer yet.

From backend:
- python -m app.jobs.v510_three_league_archive --verify-pilot
- python -m app.jobs.v510_three_league_archive
- python -m app.jobs.v510_three_league_archive --league 2 --year 2026 --allow-provider-requests --approvals .local/v59-license-approvals.json --max-requests 500

Run one partition at a time; repeat with the same cutoff (default 2026-12-08).
Use only after reviewing account-wide remaining quota and licensing scope for
bulk local collection (the earlier pilot approval was limited to 60 matches).
Update local review references only after that review; never fabricate permission.
Estimated 1,935 matches (not observed); up to one stats request each plus fixture
pages and metadata. Pilot reuse only on exact ID, score, kickoff, league and teams.
Per-session cap 500, no shared-quota manager. Missing fields stay null. Source
failures stop collection, successful checkpoints remain. Re-fetch fixture listing
on resume; source changes block instead of overwriting. Explicit regulation proof
remains separate from final score. No R2/SQL imports or production deployment.
Season coverage/identity is not independently verified by fixture counts alone.
