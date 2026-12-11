# V5.12 isolated history
Pinned source tree e6744429ee395bc86f247348c6184bb08d4eb361, 104 candidate JSON files, CC0 LICENSE.md reviewed at the same revision. Each Git blob hash must match. Missing files are not invented. This is not a complete 50k dataset; no claim of source completeness or net-new R2 matches.
From backend:
python -m app.jobs.v512_history
python -m app.jobs.v512_history --convert-v510
python -m app.jobs.v512_history --collect-openfootball --allow-source-requests --max-files 104
Conversion pins nine observed partition hashes and counts; checks source approval record (not independent licence confirmation), dates, identities, coverage and readback. No production approval. Source scores remain observations; no invented UTC kickoff or technical values. Cached raw blobs are checked on every resume. All writes are local. No SQL/R2/Render access.
