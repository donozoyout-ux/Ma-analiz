# V5.9 isolated dynamic team history

Production promotion: NO-GO. No live endpoint, scheduled task, R2 or SQL write.
Public Bzzoiro catalog lists Portugal, Netherlands, Scotland, Greece, Denmark,
Norway, Switzerland, Poland and UEFA CL/EL/ECL. Catalog presence does not prove
account access, seasons, regulation scores, technical coverage or reuse rights.
Austria/Czechia remain unconfirmed. Verify exact league and team IDs via API.

Sources:
- https://sports.bzzoiro.com/leagues/
- https://sports.bzzoiro.com/docs/football/
- https://sports.bzzoiro.com/docs/api-license/ — review separately per new league
- https://github.com/openfootball/europe — public domain scores, no technical data
- https://github.com/openfootball/football.json — public domain JSON fallback candidate
- https://football-data.co.uk/contact.php — no automatic reuse without review

No general-purpose scraping or permission bypass. OpenFootball fallback import
is a future adapter, not implemented in this pilot. Actual authenticated
provider coverage not tested by CI. Provider response schema (explicit side IDs,
league association and regulation proof) is fail-closed; adapt only against
real evidence. Do not promote reported final scores as normal-time results.

Local commands, from backend:
- python -m app.jobs.dynamic_team_history (zero-request dry-run)
- python -m app.jobs.dynamic_team_history --catalog --allow-provider-requests --max-requests 10
- collect with --league-id, --team-id, --team-name, --approval-file, --before,
  --window 20, --allow-provider-requests, --max-requests 50.
Approval file requires source=bzzoiro, exact string league_id, approved=true,
license_url=https://sports.bzzoiro.com/docs/api-license/ and review_reference
documenting a real reviewed permission. The file is an operator assertion,
not independent proof. Never commit credentials or fabricated approvals.
Run only with local key and verified remaining shared account quota.
Per-process request cap is not a global quota manager.
Output is content-addressed JSON with SHA-256, no overwrite. Missing values
remain null/absent. Production publication requires independent license,
identity, source coverage, chronology and integrity verification.

## Three-league pilot
From backend: python -m app.jobs.v59_three_league_pilot (zero IO).
With local BZZOIRO_API_KEY and verified shared quota: python -m app.jobs.v59_three_league_pilot --allow-provider-requests --max-requests 85
Without approvals this only discovers catalog, identities and seasons (normally 7 requests).
After independent per-league permission review, supply --approvals path/to/local.json,
a mapping keyed by verified string league ID to the approval objects described above.
Pilot collects up to 20 matches each and reports 5/10/20 coverage; it never promotes.
Actual IDs, response schema and account access remain unverified until this local run.
