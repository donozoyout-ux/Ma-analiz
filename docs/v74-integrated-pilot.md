# V7.4 integrated candidate / free odds pilot

Based on PR #158 plus PR #157 archive/selected-team-logo changes. Original PRs remain separate. Do not merge both on top of this integrated candidate.

## Provider contract checked 2026-12-13

- https://sports.bzzoiro.com/docs/football/events/ : GET /api/v2/events/{id}/odds/ returns 11 decimal consensus fields, nullable, with last_update_at (provider polling time, NOT price-change time).
- https://sports.bzzoiro.com/docs/conventions/ : 7500 requests/day per free football account, UTC reset; RateLimit and RateLimit-Policy headers. No separate quota allocated to the pilot.
- https://sports.bzzoiro.com/pricing/ : bookmaker-specific opening/closing prices are a paid feature. Free consensus observations are not certified opening or closing.
- https://sports.bzzoiro.com/docs/api-license/ : internal retention and app display permitted; no standalone raw data redistribution.
- https://sports.bzzoiro.com/docs/static-data/ : team logos for identification. Missing logo falls back to initials, including blank 1x1 images.

## Local probe only

From backend, substitute actual provider IDs and exact kickoff from the verified local daily bulletin:

    python -m app.jobs.v74_consensus_pilot --event-id EVENT --league-id LEAGUE --home-id HOME --away-id AWAY --kickoff ISO_TIMESTAMP

Default dry run: zero network requests. Add --execute only after checking remaining provider quota in existing account and confirming the local identity. Do not invent IDs. No new accounts, paid endpoint, subscription, polling schedule, R2 writes or Render changes. Token entered through hidden terminal prompt, never saved. One local attempt reservation per UTC day, at most two GETs, no retries. Stop if quota headers cannot confirm the free allowance or remaining quota falls below 1500. The preflight account quota check is manual; no cross-process reservation with the existing worker, so do not run concurrently with bulk backfill. A denied request consumes the local attempt reservation. Turkey league excluded until source rights clear.

Result: local JSON in LOCALAPPDATA/MacAnaliz/v74-odds-pilot, marked publishable=false. Provider response hashes, actual observation time and known/null fields. Not a public data feed, no R2 transfer. First observation is not opening, last is not closing. A real successful response on the existing account is still needed before connecting the UI. Test data are synthetic. No scheduler modifications.

## Release gate

Both original PRs remain draft. Combined CI must pass; real logo rendering and pilot result must be inspected separately. Archive count stays 6339; no new historical rows certified.
