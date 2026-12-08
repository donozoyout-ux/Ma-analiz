# V5.11 score-first staging
50,000 is a target, not a verified count. No production write path.
Run from backend:
- python -m app.jobs.v511_history
- python -m app.jobs.v511_history --inventory --allow-r2-read --max-reads 1000
Inventory lists current visible bucket objects and sums bytes; not GB-month billing,
versions or other buckets. Scans bounded Parquet objects and labels raw candidate
coverage, not verified unique matches. Unscoped, skipped and failed objects are
reported; do not interpret unscanned partitions as absent. Use read-only R2 credentials.
Local reports may contain archive keys; do not publish them.
5/7/8 decimal GB flags are advisory, not an enforced production write gate.
OpenFootball supports only pinned football.json resources with per-resource review:
source, league, year, revision, expected_name, licence CC0-1.0, approved, review_reference.
Other repositories and calendar-year scopes require separate implementation/review.
Bzzoiro uses actual reviewed league and season IDs; approval requires source,
league_id, season_id, scope isolated_score_history, approved, license_url, review_reference.
Both require --allow-provider-requests and --approval. No technical calls in score stage.
OpenFootball observations are not independently verified finals. Do not infer UTC
kickoff or normal-time score. No cross-source alias merging yet; no automatic publication.
