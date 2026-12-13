# V7.4.2 — Local automatic odds tracking and fixture list

Based on PR #160. User pilot: five matches, 55/55 price fields, two day manifests, 10 GETs, zero production writes. The raw local files are not available to CI; the next rehearsal must independently read their original bytes.

## Windows task (not installed automatically)

Separate task MacAnaliz-Local-Odds-V742, same Windows user, interactive login only,
every five minutes, max five due matches/10 GETs per invocation. No modifications
to MacAnaliz-Local-Daily. No remote writes from the scheduler. The shared worker
lock serializes it with the existing worker; busy lock skips/fails that tick.
Per-event cadence remains 6h/2h/30m/10m, stop before kickoff.
Pinned checkout SHA, no tracked edits, no elevated privileges, no task overwrite.
Installer default is dry-run. Explicit -Register plus confirmation is necessary;
token is entered through SecureString and encrypted by user-scoped Windows DPAPI.
Runner decrypts only for the child process environment, then removes the variable.
Do not use an exposed token; rotate and update the existing worker separately.

From the backend directory of a verified dedicated checkout:

    .\scripts\install_v742_odds_task.ps1 -Python (Resolve-Path .\.venv\Scripts\python.exe).Path -Backend (Get-Location).Path

This only previews. Do not add -Register until separately approved and actual
Windows rehearsal passes. CI checks PowerShell syntax, not task registration.
The task runs only while the user is logged in; sleeping/offline PCs do not collect.

## Quota

800 odds GET/day, local combined 6000 ceiling at the moment of odds collection,
existing worker retains its configured 6500 ceiling. Every attempt reserved
before sending in the shared quota.json, plus odds-specific UTC budget.
On first eligible automatic tick of a UTC day with no receipt, one identity
GET is allowed based on the explicitly confirmed free-account configuration.
Its response must confirm football 7500/day and >=1500 remaining before any
further GET. This first GET cannot guarantee the provider's unseen balance
across other machines or jobs. The persisted receipt is conservatively reduced
by all shared requests since it was observed. Invalid quota/auth/transport
response blocks odds calls for that UTC day, including crash before successful
receipt. 429 also blocks the existing shared worker quota. No retries.
Do not run independent bulk backfills in parallel. Account counters may differ
from local counters; provider headers are the authoritative observed balance.
Manual quota input accepts plain digits or comma thousands grouping.

## Immutable local snapshots and display

Existing journal and match/day immutable keys remain compatible. A separate
summary object (v741/odds/<day>/summary-<sha>.json) is derived from the exact
history manifest's first and latest observations, counts and distinct provider
poll count. Local latest-pins.json is checksum protected; staging repairs
journal checkpoints not staged by an interrupted tick for +/-2 days.
No mutable remote index and no deletion. Only when explicit history AND summary
pins are later approved can the list be populated:
MA_ANALIZ_V741_ODDS_PINS and MA_ANALIZ_V742_ODDS_LIST_PINS.
List asks existing fixtures/daily endpoint with odds=true for today/tomorrow,
one immutable summary GET per day (bounded four-entry cache), strict fixture
identity match; no public provider IDs, no per-match report fan-out. Existing
bulletin without odds parameter is unchanged. Details keep V7.4.1 history.
If missing or invalid pins, no quotes/movers. Show actual first and last
observation, TSİ timestamps, relative changes only with >=2 distinct provider
poll times and two valid prices, top five in each direction for selected
market/date/league. Never equate with certified opening/closing.

## Transfer rehearsal and explicit future approval

Use an UTF-8 JSON file of the chosen day-to-history-SHA pins, for example
the user's two pilot manifests. Default transfer is local plan only; --rehearse
uses InMemoryObjectStore, conditional create/readback and zero new writes on
second run. --inspect-remote would perform HEAD/GET only and return target-bound
plan hash, and requires local R2 credentials. Not run in CI or by this change.
--apply exists but is not authorized: Windows-only, expected bucket and HTTPS
R2 endpoint, read-only flags off, separate environment approval hash AND exact
--approved-plan AND typed confirmation. All objects preflighted before writes,
conditional create only, readback byte/hash equality, no DELETE, no overwrite,
manifest/summary after match files, never sets Render pins.
Maximum 200 objects/16 MB per plan. Partial interrupted transfer leaves
immutable objects safe for idempotent rerun; never automatically publishes.

    python -m app.jobs.v742_odds_transfer --worker-root "$env:LOCALAPPDATA\MacAnaliz\v671" --pins-file .\pilot-pins.json --rehearse

No production PUT, Render env change, deploy, task install, paid service, or
Git main merge performed by implementation. Real local rehearsal, actual task
registration and real UI verification pending.
