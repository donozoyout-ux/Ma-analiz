# V5.10 isolated archive expansion
Production NO-GO. Nine partitions, three leagues, 2024-25 through 2026-27.
Authenticated discovery IDs are encoded in SEASONS and rechecked per collection.
Pilot reported 60/60 scores and technical fields, 0/60 explicit regulation proof,
76 requests, 3 JSON files / 44,040 bytes. Verify exact hashes locally before reuse.
No raw archive files have been independently read by the GitHub reviewer yet.

From backend:
- python -m app.jobs.v510_three_league_archive --verify-pilot
- python -m app.jobs.v510_three_league_archive
- python -m app.jobs.v510_three_league_archive --league 2 --year 2026 --allow-provider-requests --approvals .local/v510-bulk-approvals.json --max-requests 500

Run one partition at a time; repeat with the same cutoff (default 2026-12-08).
Use only after reviewing account-wide remaining quota and licensing scope for
bulk local collection (the earlier pilot approval was limited to 60 matches).
Update local review references only after that review; never fabricate permission.
Estimated 2,035 matches (737 + 742 + 556; not observed). Approx. 30 fixture and metadata requests, more on resume: 2,065 requests without pilot reuse or 2,005 if all 60 match. Pilot reuse only on exact ID, score, kickoff, league and teams.
Per-session cap 500, no shared-quota manager. Missing fields stay null. Source
failures stop collection, successful checkpoints remain. Re-fetch fixture listing
on resume; source changes block instead of overwriting. Explicit regulation proof
remains separate from final score. No R2/SQL imports or production deployment.
Season coverage/identity is not independently verified by fixture counts alone.

Bulk approval requires a separate operator-reviewed record with scope
"isolated_bulk_2024_2027" in every league entry; pilot-only approval cannot pass.
After verifying all three bulk permissions and shared quota, use
python -m app.jobs.v510_three_league_archive --all --allow-provider-requests --approvals .local/v510-bulk-approvals.json --max-requests 500
One provider instance caps the entire session. Current seasons first. Repeat the
same command to resume only after checking quota; completed partitions are
revalidated and listing requests recur. Stop for validation or provider errors.
