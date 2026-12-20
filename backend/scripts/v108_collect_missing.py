"""V10.8 targeted collector: fetch the audited missing 2026-27 matches.

Reads the coverage audit JSON, re-lists finished events for the affected
leagues (licensed Bzzoiro GETs only), and for every missing match:

1. normalizes the list event into the bulk archive contract,
2. fetches the event DETAIL and applies the exact v72_freeze identity gate
   (id/league/season/status/date/teams/scores must match; never inferred),
3. fetches /stats/ and enriches corners/cards/first-half corners; a 404 or
   missing field stays null (missing is never coerced to zero),
4. stores every raw payload under v108_delta/evidence/ for auditability.

Quota: hard request ceiling (--max-requests), provider rate/quota guards,
fail-closed on 429/auth errors with a partial-results report. No writes
outside the delta directory. tr.1 2026-27 is in scope under the
account-holder-approved Bzzoiro licence exception (issue #201).

Usage (from backend/):
  python scripts/v108_collect_missing.py [--audit PATH] [--delta-dir DIR]
                                         [--date-to YYYY-MM-DD] [--max-requests N]
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import sys

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

from app.providers.base import ProviderAuthError, ProviderFailure, ProviderNotConfigured, ProviderRateLimited
from app.providers.bzzoiro import BzzoiroProvider
from app.storage.r2 import parquet_bytes, parquet_rows

AUDIT = BACKEND.parent / "reports" / "V10.8_COVERAGE_AUDIT_2026-12-19.json"
OUT = BACKEND / "data" / "bzzoiro_bulk" / "v108_delta"
EVIDENCE = OUT / "evidence"
CACHE = BACKEND / ".cache" / "bzzoiro_v108_collect"
SEASON = "2026-2027"
DATE_FROM = "2026-06-15"
DATE_TO = "2026-12-19"
MAX_REQUESTS = 400
MAX_PAGES = 12
STAT_FIELDS = ("home_corners", "away_corners", "home_yellow_cards", "away_yellow_cards",
               "home_red_cards", "away_red_cards", "first_half_home_corners", "first_half_away_corners")
SIDES = ("home", "away")

#: league -> (bzzoiro league id, bzzoiro season id)
#: V10.8 expansion (issue #201 approval): tr.1 under the approved Bzzoiro
#: licence exception + the eight archive-expansion leagues discovered in
#: reports/V10.8_season_discovery.json.
SCOPE = {
    "en.pl": ("1", "1058"), "es.1": ("3", "1307"), "it.1": ("4", "1375"),
    "de.bl1": ("5", "1091"), "fr.1": ("6", "1311"), "be.1": ("14", "1327"),
    "uefa.cl": ("7", "1112"), "uefa.el": ("8", "1269"), "uefa.ecl": ("83", "1606"),
    "tr.1": ("11", "1539"), "en.2": ("12", "1111"), "en.3": ("86", "1655"),
    "en.4": ("87", "1674"), "de.2": ("94", "1967"), "nl.1": ("10", "1268"),
    "pt.1": ("2", "1310"), "sco.1": ("13", "1355"), "gr.1": ("24", "1569"),
}

requests_used = 0


class Abort(RuntimeError):
    pass


def _guard():
    global requests_used
    if requests_used >= MAX_REQUESTS:
        raise Abort("REQUEST_CEILING")
    requests_used += 1


def _identity(row, event, raw_sha):
    """Exact v72_freeze attach_identity gate against the fetched detail."""
    try:
        kick = datetime.fromisoformat(str(event.get("event_date", "")).replace("Z", "+00:00"))
    except ValueError:
        return False
    if kick.tzinfo is None or kick != row["kickoff_utc"]:
        return False
    if not (row["provider"] == "bzzoiro"
            and str(event.get("id")) == row["provider_match_id"]
            and str(event.get("league_id")) == row["league_id"]
            and str(event.get("season_id")) == row["provider_season"]
            and event.get("competition", row["league"]) == row["league"]
            and str(event.get("status", "")).upper() == row["status"] == "FINISHED"
            and all(event.get(k) == row[k] for k in ("home_team", "away_team", "home_score", "away_score"))):
        return False
    pair = [event.get(s + "_team_id") for s in SIDES]
    if not all(type(i) is int and i > 0 for i in pair) or pair[0] == pair[1]:
        return False
    if any(row.get(k) not in (None, i) for k, i in zip([s + "_provider_team_id" for s in SIDES], pair)):
        return False
    row.update(zip([s + "_provider_team_id" for s in SIDES], pair))
    row["identity_receipt_sha256"] = raw_sha
    return True


def collect_league(provider, league, wanted):
    lid, sid = SCOPE[league]
    events, offset, pages = [], 0, 0
    while pages < MAX_PAGES:
        _guard()
        try:
            page = provider.list_events(league_id=lid, season_id=sid, status="finished",
                                        date_from=datetime.fromisoformat(DATE_FROM).date(),
                                        date_to=datetime.fromisoformat(DATE_TO).date(),
                                        limit=200, offset=offset)
        except ProviderRateLimited:
            raise Abort("PROVIDER_RATE_LIMITED") from None
        except ProviderFailure as exc:
            raise Abort(f"PROVIDER:{exc.code}") from exc
        rows = page["results"]
        events.extend(rows)
        pages += 1
        if not page.get("next") or not rows:
            break
        offset += len(rows)
    found = {}
    for event in events:
        mid = str(event.get("id", ""))
        if mid in wanted and mid not in found:
            found[mid] = event
    return found, len(events)


def main():
    global AUDIT, OUT, EVIDENCE, DATE_TO, MAX_REQUESTS
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--audit", type=Path, default=AUDIT, help="coverage audit JSON input")
    parser.add_argument("--delta-dir", type=Path, default=OUT, help="output directory for rows/evidence/report")
    parser.add_argument("--date-to", default=DATE_TO, help="provider date_to (default 2026-12-19)")
    parser.add_argument("--max-requests", type=int, default=MAX_REQUESTS,
                        help="hard request ceiling for this run (provider quota guards still apply)")
    args = parser.parse_args()
    AUDIT, OUT = args.audit, args.delta_dir
    EVIDENCE = OUT / "evidence"
    DATE_TO = args.date_to
    MAX_REQUESTS = args.max_requests
    if not AUDIT.exists():
        raise SystemExit(f"AUDIT_MISSING: {AUDIT}")
    audit = json.loads(AUDIT.read_text(encoding="utf-8"))
    wanted = {row["league"]: set(row.get("missing_ids", [])) for row in audit["leagues"]
              if row.get("missing_from_archive", 0) > 0 and row["league"] in SCOPE}
    # The audit truncates missing_ids at 500; refuse silently-partial inputs.
    for row in audit["leagues"]:
        if row.get("missing_from_archive", 0) > len(row.get("missing_ids", [])):
            raise SystemExit("AUDIT_IDS_TRUNCATED")
    if not any(wanted.values()):
        print("NOTHING_TO_COLLECT")
        return
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    provider = BzzoiroProvider(cache_dir=CACHE)
    rows, report = [], {"schema": "v108-collection-1", "started_at": datetime.now(timezone.utc).isoformat(),
                        "league_reports": {}, "aborted": None}
    try:
        for league, ids in wanted.items():
            if not ids:
                continue
            entry = {"wanted": len(ids), "listed_finished": 0, "collected": 0, "identity_ok": 0,
                     "stats_ok": 0, "stats_null": 0, "rejected": []}
            report["league_reports"][league] = entry
            try:
                found, listed = collect_league(provider, league, ids)
            except Abort as exc:
                entry["error"] = str(exc)
                report["aborted"] = str(exc)
                break
            entry["listed_finished"] = listed
            stop = False
            for mid in sorted(ids):
                event = found.get(mid)
                if event is None:
                    entry["rejected"].append({"id": mid, "reason": "NOT_IN_FINISHED_LIST"})
                    continue
                try:
                    row = provider.normalize_event(event)
                except ProviderFailure as exc:
                    entry["rejected"].append({"id": mid, "reason": f"NORMALIZE:{exc.code}"})
                    continue
                if row["status"] != "FINISHED" or type(row["home_score"]) is not int or type(row["away_score"]) is not int:
                    entry["rejected"].append({"id": mid, "reason": "NOT_FINAL_OR_NO_SCORE"})
                    continue
                row["league"] = league
                row["provider_season"] = row["season"]
                row["season"] = SEASON
                _guard()
                try:
                    detail = provider.get_event(mid)
                except ProviderFailure as exc:
                    code = getattr(exc, "code", "")
                    if code == "PROVIDER_RATE_LIMITED":
                        # Stop the whole run gracefully; collected rows are
                        # still written and a rerun resumes from the cache.
                        entry["rejected"].append({"id": mid, "reason": "DETAIL:PROVIDER_RATE_LIMITED"})
                        stop = True
                        break
                    entry["rejected"].append({"id": mid, "reason": f"DETAIL:{code}"})
                    continue
                raw = json.dumps(detail, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
                (EVIDENCE / f"detail_{mid}.json").write_bytes(raw)
                if not _identity(row, detail, sha256(raw).hexdigest()):
                    entry["rejected"].append({"id": mid, "reason": "IDENTITY_CONFLICT"})
                    continue
                entry["identity_ok"] += 1
                row["referee_id"] = event.get("referee_id")
                row["home_provider_team_id"] = event.get("home_team_id")
                row["away_provider_team_id"] = event.get("away_team_id")
                for field in STAT_FIELDS:
                    row.setdefault(field, None)
                row.setdefault("statistics_cache_observed_at", None)
                row.setdefault("statistics_payload_sha256", None)
                _guard()
                try:
                    stats = provider.get_event_statistics(mid)
                    stats_raw = json.dumps(stats, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
                    (EVIDENCE / f"stats_{mid}.json").write_bytes(stats_raw)
                    row.update(BzzoiroProvider.enrich_from_statistics(row, stats))
                    row["statistics_cache_observed_at"] = datetime.now(timezone.utc).isoformat()
                    row["statistics_payload_sha256"] = sha256(stats_raw).hexdigest()
                    entry["stats_ok"] += any(row.get(f) is not None for f in STAT_FIELDS)
                    entry["stats_null"] += not any(row.get(f) is not None for f in STAT_FIELDS)
                except ProviderFailure as exc:
                    code = getattr(exc, "code", "PROVIDER_ERROR")
                    if code == "PROVIDER_RATE_LIMITED":
                        entry["rejected"].append({"id": mid, "reason": "STATS:PROVIDER_RATE_LIMITED"})
                        stop = True
                        break
                    if "404" in str(exc):
                        entry["stats_null"] += 1  # terminal: stats absent stays null
                    else:
                        entry["rejected"].append({"id": mid, "reason": f"STATS:{code}"})
                        continue
                rows.append(row)
                entry["collected"] += 1
            if stop:
                report["aborted"] = "PROVIDER_RATE_LIMITED"
                break
    except Abort as exc:
        # Request ceiling or provider abort mid-match: keep collected rows.
        report["aborted"] = str(exc)
    finally:
        provider.close()
    report["requests_used"] = requests_used
    report["finished_at"] = datetime.now(timezone.utc).isoformat()
    if rows:
        payload = parquet_bytes(rows)
        assert len(parquet_rows(payload)) == len(rows)
        (OUT / "rows.parquet").write_bytes(payload)
        report["rows_parquet_sha256"] = sha256(payload).hexdigest()
    report["rows"] = len(rows)
    (OUT / "collection-report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items() if k != "league_reports"}, ensure_ascii=False, indent=2))
    for league, entry in report["league_reports"].items():
        print(league, {k: v for k, v in entry.items() if k != "rejected"},
              "rejected:", entry["rejected"][:10])


if __name__ == "__main__":
    try:
        main()
    except (ProviderAuthError, ProviderNotConfigured) as exc:
        print("COLLECT_FAILED", getattr(exc, "code", type(exc).__name__))
        raise SystemExit(1)
    except Abort as exc:
        print("COLLECT_ABORTED", exc)
        raise SystemExit(2)
