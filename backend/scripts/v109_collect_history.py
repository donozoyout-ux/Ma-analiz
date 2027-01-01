"""V10.9 historical collector: corners/cards for past seasons into a delta parquet.

Generalises the V10.8 collector to arbitrary (league, season) targets. For each
target season it lists the FINISHED Bzzoiro events, normalises each into the v72
archive row contract, applies the exact v72_freeze identity gate against the
fetched detail, and enriches corners / yellow / red / first-half corners from
/events/{id}/stats/ (a missing field or a 404 stays null - never coerced to zero).

Output is a delta (rows.parquet + collection-report.json) only. This script never
writes to production; publishing is the separate, append-only v108_archive_append
step performed after review. Quota-guarded (--max-requests) and fail-closed on
429/auth. Bzzoiro season ids come from the V10.9 discovery (reports/V10.9_*).

Usage (from backend/):
  python scripts/v109_collect_history.py --league en.pl --season 2023
      [--league es.1 --season 2024 ...] [--delta-dir DIR] [--max-requests N]
      [--skip-existing]
"""
from __future__ import annotations

import argparse
from datetime import date, datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import sys

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

from app.providers.base import ProviderAuthError, ProviderFailure, ProviderNotConfigured, ProviderRateLimited
from app.providers.bzzoiro import BzzoiroProvider
from app.storage.r2 import parquet_bytes, parquet_rows

OUT = BACKEND / "data" / "bzzoiro_bulk" / "v109_delta"
CACHE = BACKEND / ".cache" / "bzz_v109_collect"
MAX_REQUESTS = 400
MAX_PAGES = 12
STAT_FIELDS = ("home_corners", "away_corners", "home_yellow_cards", "away_yellow_cards",
               "home_red_cards", "away_red_cards", "first_half_home_corners", "first_half_away_corners")
SIDES = ("home", "away")


def skip_existing_default_pin():
    """The newest cumulative approved base pin for --skip-existing.

    Every approved append supersedes its predecessor (append-only chain), so
    the max-row-count approved pin IS the full live archive. A frozen
    historical default here would silently re-collect matches already
    published - wasted quota and duplicate rows rejected at append time.
    """
    from app.api.v751_history_coverage import BASE_COUNTS
    return max(BASE_COUNTS, key=BASE_COUNTS.get)


#: Bzzoiro league id per archive league key (V10.8 scope + V110 expansion;
#: must agree with bzzoiro_reader.BZZOIRO_ARCHIVE_LEAGUE_IDS - pinned by test).
LEAGUE_IDS = {
    "en.pl": "1", "es.1": "3", "it.1": "4", "de.bl1": "5", "fr.1": "6",
    "be.1": "14", "tr.1": "11", "en.2": "12", "en.3": "86", "en.4": "87",
    "de.2": "94", "nl.1": "10", "pt.1": "2", "sco.1": "13", "gr.1": "24",
    # V110 (account-holder request 2027-01-01): European top divisions +
    # major second tiers. Source: reports/V110_league_catalog.json.
    "at.1": "96", "cz.1": "99", "dk.1": "84", "fi.1": "55", "pl.1": "25",
    "ro.1": "23", "sk.1": "109", "se.1": "26", "ch.1": "15", "no.1": "54",
    "bg.1": "22", "it.2": "100", "fr.2": "89", "nl.2": "108", "pt.2": "88",
    "es.2": "38", "tr.2": "107", "sco.2": "130",
}
#: Bzzoiro season id per (league, start year); year = season start (2023 == 2023-24).
#: Source: V10.9 discovery probe (list_seasons), cross-checked against production.
SEASON_IDS = {
    "en.pl": {2021: "333", 2022: "334", 2023: "335", 2024: "336", 2025: "337"},
    "es.1": {2021: "290", 2022: "291", 2023: "292", 2024: "293", 2025: "294"},
    "it.1": {2021: "354", 2022: "355", 2023: "356", 2024: "357", 2025: "358"},
    "de.bl1": {2021: "224", 2022: "225", 2023: "226", 2024: "227", 2025: "228"},
    "fr.1": {2021: "313", 2022: "314", 2023: "315", 2024: "316", 2025: "317"},
    "be.1": {2021: "679", 2022: "678", 2023: "677", 2024: "676", 2025: "338"},
    "tr.1": {2021: "851", 2022: "850", 2023: "378", 2024: "379", 2025: "380"},
    "en.2": {2021: "239", 2022: "240", 2023: "241", 2024: "242", 2025: "243"},
    "en.3": {2021: "1660", 2022: "1659", 2023: "1658", 2024: "1657", 2025: "1656"},
    "en.4": {2021: "1679", 2022: "1678", 2023: "1677", 2024: "1676", 2025: "1675"},
    "de.2": {2021: "1972", 2022: "1971", 2023: "1970", 2024: "1969", 2025: "1968"},
    "nl.1": {2021: "275", 2022: "276", 2023: "277", 2024: "278", 2025: "279"},
    "pt.1": {2021: "301", 2022: "302", 2023: "303", 2024: "304", 2025: "305"},
    "sco.1": {2021: "729", 2022: "728", 2023: "343", 2024: "344", 2025: "345"},
    "gr.1": {2021: "784", 2022: "783", 2023: "362", 2024: "363", 2025: "364"},
    # V110 (account-holder request 2027-01-01). Source: reports/
    # V110_historical_seasons.json (list_seasons probe); the 2026 ids were
    # cross-checked against bzzoiro_reader.BZZOIRO_V110_SEASON_IDS with zero
    # mismatches at generation time.
    "at.1": {2021: "2004", 2022: "2003", 2023: "2002", 2024: "2001", 2025: "2000", 2026: "1999"},
    "bg.1": {2021: "644", 2022: "643", 2023: "319", 2024: "320", 2025: "321", 2026: "1326"},
    "ch.1": {2021: "822", 2022: "821", 2023: "369", 2024: "370", 2025: "371", 2026: "1395"},
    "cz.1": {2021: "2070", 2022: "2069", 2023: "2068", 2024: "2067", 2025: "2066", 2026: "2065"},
    "dk.1": {2021: "1617", 2022: "1616", 2023: "1615", 2024: "1614", 2025: "1613", 2026: "1612"},
    "es.2": {2021: "1361", 2022: "1360", 2023: "1359", 2024: "1358", 2025: "1357", 2026: "1356"},
    "fi.1": {2021: "1451", 2022: "1450", 2023: "1449", 2024: "1448", 2025: "1447", 2026: "1446"},
    "fr.2": {2021: "1853", 2022: "1852", 2023: "1851", 2024: "1850", 2025: "1849", 2026: "1848"},
    "it.2": {2021: "2089", 2022: "2088", 2023: "2087", 2024: "2086", 2025: "2085", 2026: "2084"},
    "nl.2": {2021: "2225", 2022: "2224", 2023: "2223", 2024: "2222", 2025: "2221", 2026: "2220"},
    "no.1": {2021: "1235", 2022: "1234", 2023: "1233", 2024: "1232", 2025: "1231", 2026: "1230"},
    "pl.1": {2021: "438", 2022: "437", 2023: "269", 2024: "270", 2025: "271", 2026: "1229"},
    "pt.2": {2021: "1698", 2022: "1697", 2023: "1696", 2024: "1695", 2025: "1694", 2026: "1693"},
    "ro.1": {2021: "833", 2022: "832", 2023: "1713", 2024: "1712", 2025: "374", 2026: "1396"},
    "sco.2": {2021: "2474", 2022: "2473", 2023: "2472", 2024: "2471", 2025: "2470", 2026: "2469"},
    "se.1": {2021: "14", 2022: "13", 2023: "12", 2024: "11", 2025: "10", 2026: "9"},
    "sk.1": {2021: "2248", 2022: "2247", 2023: "2246", 2024: "2245", 2025: "2244", 2026: "2243"},
    "tr.2": {2021: "2206", 2022: "2205", 2023: "2204", 2024: "2203", 2025: "2202", 2026: "2201"},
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


def season_window(year):
    return date(year, 6, 1), date(year + 1, 9, 30)


def collect_season(provider, league, year, evidence, skip_ids, entry):
    lid = LEAGUE_IDS[league]
    sid = SEASON_IDS[league][year]
    date_from, date_to = season_window(year)
    events, offset, pages = [], 0, 0
    while pages < MAX_PAGES:
        _guard()
        try:
            page = provider.list_events(league_id=lid, season_id=sid, status="finished",
                                        date_from=date_from, date_to=date_to, limit=200, offset=offset)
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
    entry["listed_finished"] = len(events)
    stop = False
    for event in events:
        mid = str(event.get("id", ""))
        if not mid or mid in skip_ids:
            if mid in skip_ids:
                entry["skipped_existing"] += 1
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
        row["season"] = f"{year}-{year + 1}"
        _guard()
        try:
            detail = provider.get_event(mid)
        except ProviderFailure as exc:
            code = getattr(exc, "code", "")
            if code == "PROVIDER_RATE_LIMITED":
                entry["rejected"].append({"id": mid, "reason": "DETAIL:PROVIDER_RATE_LIMITED"})
                stop = True
                break
            entry["rejected"].append({"id": mid, "reason": f"DETAIL:{code}"})
            continue
        raw = json.dumps(detail, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
        (evidence / f"detail_{mid}.json").write_bytes(raw)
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
            (evidence / f"stats_{mid}.json").write_bytes(stats_raw)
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
                entry["stats_null"] += 1
            else:
                entry["rejected"].append({"id": mid, "reason": f"STATS:{code}"})
                continue
        skip_ids.add(mid)
        yield row, entry
        if stop:
            break


def main():
    global MAX_REQUESTS, OUT
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--league", action="append", required=True)
    parser.add_argument("--season", action="append", required=True, type=int,
                        help="season start year, e.g. 2023 for 2023-2024")
    parser.add_argument("--delta-dir", type=Path, default=OUT)
    parser.add_argument("--max-requests", type=int, default=MAX_REQUESTS)
    parser.add_argument("--skip-existing", action="store_true",
                        help="skip provider_match_ids already in the live base archive")
    args = parser.parse_args()
    MAX_REQUESTS = args.max_requests
    OUT = args.delta_dir
    evidence = OUT / "evidence"
    evidence.mkdir(parents=True, exist_ok=True)

    targets = []
    for league in args.league:
        if league not in LEAGUE_IDS:
            raise SystemExit(f"UNKNOWN_LEAGUE: {league}")
        for year in args.season:
            if year not in SEASON_IDS.get(league, {}):
                raise SystemExit(f"NO_SEASON_ID: {league} {year}")
            targets.append((league, year))

    skip_ids = set()
    if args.skip_existing:
        import os
        os.environ.setdefault("MA_ANALIZ_V72_MANIFEST_SHA",
                              skip_existing_default_pin())
        from app.api.local_archive import _candidate
        archive = _candidate()
        if archive:
            for part in archive.parts:
                for mid, _ in part["index"]:
                    skip_ids.add(str(mid))
        print(f"skip-existing: {len(skip_ids)} archive ids loaded")

    provider = BzzoiroProvider(cache_dir=CACHE)
    rows, report = [], {"schema": "v109-collection-1", "started_at": datetime.now(timezone.utc).isoformat(),
                        "targets": [f"{lg}/{yr}-{yr + 1}" for lg, yr in targets],
                        "season_reports": {}, "aborted": None}
    try:
        for league, year in targets:
            key = f"{league}/{year}-{year + 1}"
            entry = {"season": f"{year}-{year + 1}", "listed_finished": 0, "collected": 0,
                     "identity_ok": 0, "stats_ok": 0, "stats_null": 0, "skipped_existing": 0,
                     "rejected": []}
            report["season_reports"][key] = entry
            try:
                gen = collect_season(provider, league, year, evidence, skip_ids, entry)
                for row, _e in gen:
                    rows.append(row)
                    entry["collected"] += 1
            except Abort as exc:
                entry["error"] = str(exc)
                report["aborted"] = str(exc)
                break
    except Abort as exc:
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
    print(json.dumps({k: v for k, v in report.items() if k != "season_reports"}, ensure_ascii=False, indent=2))
    for key, entry in report["season_reports"].items():
        print(key, {k: v for k, v in entry.items() if k != "rejected"}, "rejected:", entry["rejected"][:6])


if __name__ == "__main__":
    try:
        main()
    except (ProviderAuthError, ProviderNotConfigured) as exc:
        print("COLLECT_FAILED", getattr(exc, "code", type(exc).__name__))
        raise SystemExit(1)
    except Abort as exc:
        print("COLLECT_ABORTED", exc)
        raise SystemExit(2)