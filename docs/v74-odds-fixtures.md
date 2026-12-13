# V7.4 — Fixture and odds interface

Source: user's second oran-analizi-ekrani-tasarimi ZIP, specifically components/matches/match-list-view.tsx, match-table.tsx, odds-cell.tsx, top-movers.tsx, and odds/odds-analysis-view.tsx. Adapted to existing design tokens and API instead of copying sample-data, fake movements, sample teams or extra dependencies.

- /oran-analizi/maclar: today's and tomorrow's real daily bulletin, league sections, status, score (when reported), 1X2, 2.5 totals and BTTS table, opening/last-price empty states, top-movers empty state.
- /oran-analizi?mac=<fixture-id>: exact selected fixture, existing model probabilities and theoretical odds, H2H, missing-market and uncertainty states, history range selection (no chart without evidence).
- No automatic per-fixture analysis requests from the list page.
- No changes to backend, existing model, signed forecasts, R2, worker, deployment or environment.

## Provider research (2026-12-13)

1. Bzzoiro: https://sports.bzzoiro.com/ documents free consensus odds and REST /api/v2/odds/?event_id=... . Its published pricing separates per-bookmaker open/close snapshots and deep movements into paid products. Account-specific free endpoint coverage, timestamps, fields and storage/display rights must be confirmed before integration. No provider requests made.
2. The Odds API: https://the-odds-api.com/ advertises 500 free credits/month, excludes historical odds. A quota-constrained observational pilot could record available current prices if terms and scope allow. No historical reconstruction from today's quote.
3. Football-Data: https://football-data.co.uk/downloadm.php publishes free historical CSVs with opening-period and closing columns where available. This is not a live snapshot API. Terms and redistribution permission must be reviewed separately; do not import to a public archive based solely on free download.
4. Odds-API.io: https://odds-api.io/historical-odds-api offers a historical sample, not free full history. Do not activate paid access.

## Future data gate

Before adding quotes: confirm licensing and quotas, exact fixture identity, bookmaker or explicitly identified consensus, market/line/selection semantics, decimal odds >1, observation timestamp and provenance. Keep first observed separate from provider-confirmed opening, and last observed separate from confirmed pre-kickoff closing. Never use in-play data as closing or invent movement points. Do not compare unmatched market lines or pool unrelated books. Source and observation time must be visible. Do not enable collection or R2 writes without explicit approval. Current price/history/marj remain missing, not zero.

The isolated browser regression uses localhost synthetic fixtures only. Production remains untouched.