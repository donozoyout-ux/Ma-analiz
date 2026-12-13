# V7.4.1 — Local consensus odds tracking

Based on integrated PR #159. The prior one-event pilot returned 11/11 values
and remaining quota 7359 according to the user's terminal; no actual JSON was
available to this change. No real provider requests are made in CI.

## Collection and shared quota

The opt-in Windows tick reads the checksum-verified existing v671 state.json.
It accepts only licensed supported Bzzoiro fixtures with exact provider IDs,
UUID, ordered teams, date and kickoff, recent source observation (24 h), no
score or schedule conflict, and a future kickoff within 48 h. Turkey excluded.
Each due fixture uses two GETs: exact event revalidation and consensus odds.
No redirects, retries, in-play collection, discovery or paid endpoints.

| Before kickoff | Minimum time between attempts |
|---|---|
| 24–48 h | 6 h |
| 6–24 h | 2 h |
| 1–6 h | 30 min |
| 0–1 h | 10 min |

The existing worker.lock serializes both jobs. Both reserve from the existing
quota.json BEFORE every HTTP attempt. The odds tick additionally limits its
own attempts to 800 GET/day, shared local requests to at most 6000 at the
time it runs, and max 20 matches per tick. The existing worker retains its
own configured limit (normally 6500). This does not reserve quota across
other computers, historical jobs, or prior independent one-event pilots.
Operator must verify the free-account remaining quota before every live tick;
provider headers after each GET must confirm 7500/day and >=1500 remaining.
429 blocks the shared worker quota until UTC rollover. A low reserve, failed
identity, bad timestamp, HTTP or data error stops the odds tick, without retry.
No automated scheduler or change to daily worker was installed.

## Local invocation (not executed by CI)

Use a separate checkout of this candidate, from its backend folder.
With existing dependencies installed:

    python -m app.jobs.v741_odds_daily --worker-root "$env:LOCALAPPDATA\MacAnaliz\v671" --max-events 1

The default mode only plans, with zero network requests. For an explicitly
approved local trial, add --collect-local, confirm LOCAL ODDS TICK, enter
the actual remaining free quota and token in the hidden prompt. Do not run
parallel historical backfill. No production environment or remote credentials
are needed. A busy shared lock stops the tick. Repeated executions obey
minimum attempt spacing. No automatic startup registration.

## Archive and display

Local journal: v671/odds-v741/journal.json, checksum protected.
Local immutable outbox: v741/odds/<Istanbul-day>/<match-UUID>/<SHA256>.json,
and per-day manifest-<SHA256>.json. Every observation has local UTC capture
time, provider poll time, nullable consensus values and evidence hashes.
Opening/closing are explicitly null. Same provider poll may be observed more
than once; conflicting values for the same poll or time regression fail closed.
Day manifests and transfer plan are SHA-bound, idempotent, no raw bulk export.
The bounded reader is tested with InMemoryObjectStore only.
There is intentionally no production upload implementation or authorization.
The existing scheduler, signed forecasts and R2 pins stay unchanged.

A future separately approved release can set MA_ANALIZ_V741_ODDS_PINS to
a small map of verified day pins, after transfer/readback. Until then the
selected-match report returns no market observations. Reader performs only
bounded GET of the explicit manifest and selected object's hash, checks identity
and times, and redacts provider IDs and evidence hashes. A mismatch returns
unavailable, not fabricated data. Historical odds views not expanded.
The list still has empty price/movers cells; no bulk odds endpoint is exposed.

Detail UI shows 1X2, goal totals 1.5/2.5/3.5 and BTTS consensus. The chart
uses actual observation times, null gaps, no interpolated observations;
range is relative to the last stored observation. First and latest are not
provider-confirmed opening or closing. The latest market row must contain
all equivalent outcomes to calculate normalized inverse-odds probabilities.
Differences are model minus normalized market in percentage points;
the aggregate is half the sum of absolute differences. No bookmaker margin,
calibration, prediction of returns, or guaranteed outcomes are inferred.
Model outputs remain immutable. Unsupported markets stay empty.

## Release gates

CI uses synthetic data and isolated transport/storage. Real multi-event
local collection, measured daily quota, actual logo/price UI and separately
approved production transfer/deploy remain pending. Monitor journal size
(10000 fixtures hard stop), archive storage and remote request budget before
any unattended operation. No production writes, deletes or deployments.
