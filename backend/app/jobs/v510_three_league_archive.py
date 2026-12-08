"""V5.10 local-only collection; no R2, SQL or production integration."""
from __future__ import annotations
import argparse
from datetime import date, datetime, timedelta
import hashlib
import json
from pathlib import Path

from app.jobs.dynamic_team_history import ISTANBUL, LICENSE_URL, write_isolated
from app.jobs.dynamic_team_identity import event_league, event_side, positive_id
from app.providers.bzzoiro import BzzoiroProvider
from app.providers.base import ProviderFailure

# IDs observed in the authenticated 2026-12-08 discovery; recheck before fetch.
SEASONS = {"2": {2024: "304", 2025: "305", 2026: "1310"},
           "10": {2024: "278", 2025: "279", 2026: "1268"},
           "13": {2024: "344", 2025: "345", 2026: "1355"}}
PILOT = {
    "2": ("37", "bad05985de4d29e9abb710992dd3778448e1d52ba868e66503a368cfa3e2551b", 14582),
    "10": ("115", "a905465abed4c1464483d189fa49c7ac6767de832f32bb1d9e0b39c169479bef", 14800),
    "13": ("132", "20219db7fde0ba44a466c3e0219f4559dbddb25f06ecec075176ec91856ab784", 14658),
}
FIELDS = ("home_corners", "away_corners", "home_yellow_cards", "away_yellow_cards",
          "home_red_cards", "away_red_cards", "first_half_home_corners", "first_half_away_corners")


def approved(approval, league):
    return (isinstance(approval, dict) and approval.get("source") == "bzzoiro"
            and approval.get("league_id") == league and approval.get("approved") is True
            and approval.get("license_url") == LICENSE_URL and bool(str(approval.get("review_reference") or "").strip()))


def bulk_approved(approval, league):
    return approved(approval, league) and approval.get("scope") == "isolated_bulk_2024_2027"


def valid_row(row, league, before):
    if str(row.get("league_id")) != league or row.get("status") != "FINISHED":
        raise ValueError("ROW_SCOPE_OR_STATUS")
    for key in ("provider_match_id", "home_provider_team_id", "away_provider_team_id"):
        if not positive_id(row.get(key)):
            raise ValueError("ROW_IDENTITY")
    if str(row["home_provider_team_id"]) == str(row["away_provider_team_id"]):
        raise ValueError("ROW_IDENTITY")
    stamp = datetime.fromisoformat(str(row["kickoff_utc"]).replace("Z", "+00:00"))
    if stamp.tzinfo is None or not date(2024, 7, 1) <= stamp.astimezone(ISTANBUL).date() < before:
        raise ValueError("ROW_DATE")
    for field in ("home_score", "away_score", *FIELDS):
        value = row.get(field)
        if value is None and field in FIELDS:
            continue
        if type(value) is not int or value < 0:
            raise ValueError("ROW_VALUE")
    if row.get("provider") != "bzzoiro":
        raise ValueError("ROW_SOURCE")


def verify_pilot(directory):
    result, rows = [], {}
    for league, (team, digest, size) in PILOT.items():
        data = (Path(directory) / (digest + ".json")).read_bytes()
        if len(data) != size or hashlib.sha256(data).hexdigest() != digest:
            raise ValueError("PILOT_HASH_OR_SIZE")
        report = json.loads(data)
        if (report.get("schema") != "dynamic-team-history-isolated-v1"
            or report.get("promotion") != "NO_GO" or report.get("source") != "bzzoiro"
            or str(report.get("team_id")) != team or str(report.get("league_id")) != league
            or not approved(report.get("license_review"), league)
            or report.get("cutoff") != "2026-12-08" or len(report["rows"]) != 20):
            raise ValueError("PILOT_CONTRACT")
        ids = set()
        for row in report["rows"]:
            valid_row(row, league, date(2026, 12, 8))
            key = str(row["provider_match_id"])
            if key in ids or key in rows or team not in {str(row["home_provider_team_id"]), str(row["away_provider_team_id"])}:
                raise ValueError("PILOT_DUPLICATE_OR_TEAM")
            if not all(type(row.get(field)) is int for field in FIELDS):
                raise ValueError("PILOT_TECHNICAL_GAP")
            ids.add(key)
            rows[key] = row
        result.append({"league": league, "team": team, "rows": len(ids),
                       "sha256": digest, "bytes": size,
                       "regulation_verified": sum(row.get("regulation_verified") is True for row in report["rows"])})
    return {"status": "PILOT_INTEGRITY_VERIFIED", "rows": len(rows), "files": result,
            "promotion": "NO_GO"}, rows


def plan():
    # Planning estimates only; split-season Scotland format differs.
    estimates = {"2": 2 * 306 + 125, "10": 2 * 306 + 130, "13": 2 * 228 + 100}
    total = sum(estimates.values())
    return {"partitions": 9, "estimated_finished_matches": estimates, "total_estimate": total,
            "estimated_stats_requests_upper": total, "potential_pilot_reuse": 60,
            "additional_fixture_and_metadata_requests_estimate": 30,
            "estimated_total_requests_no_reuse": total + 30,
            "estimated_total_requests_full_reuse": total - 60 + 30,
            "suggested_session_cap": 500,
            "note": "Counts estimated, no global quota claim; verify remaining shared quota before each session.",
            "promotion": "NO_GO"}


def signature(row):
    return tuple(str(row[k]) for k in ("provider_match_id", "league_id", "home_provider_team_id",
                                      "away_provider_team_id", "home_score", "away_score")) + (
        datetime.fromisoformat(str(row["kickoff_utc"]).replace("Z", "+00:00")).isoformat(),)


def normalized(provider, raw, league, season, year, before):
    if event_league(raw) != league:
        raise ValueError("EVENT_LEAGUE_CONFLICT")
    nested = raw.get("season")
    season_ids = [v for v in (raw.get("season_id"), nested.get("id") if isinstance(nested, dict) else None) if v is not None]
    if not season_ids or any(str(v) != season for v in season_ids):
        raise ValueError("EVENT_SEASON_CONFLICT")
    payload = dict(raw)
    for side in ("home", "away"):
        pid, name = event_side(raw, side)
        if not pid:
            raise ValueError("EVENT_TEAM_CONFLICT")
        payload[side+"_team"] = name
        payload[side+"_team_id"] = pid
    if any(type(raw.get(k)) is not int or raw[k] < 0 for k in ("home_score", "away_score")):
        raise ValueError("EVENT_SCORE_INVALID")
    row = provider.normalize_event(payload)
    row["kickoff_utc"] = row["kickoff_utc"].isoformat()
    row["observed_at"] = row["observed_at"].isoformat()
    row["home_provider_team_id"] = int(payload["home_team_id"])
    row["away_provider_team_id"] = int(payload["away_team_id"])
    row["season"] = season
    row["regulation_verified"] = raw.get("regulation_verified") is True
    valid_row(row, league, before)
    if not date(year, 7, 1) <= datetime.fromisoformat(row["kickoff_utc"]).astimezone(ISTANBUL).date() < date(year+1, 7, 1):
        raise ValueError("EVENT_SEASON_DATE_CONFLICT")
    return row


def save_checkpoint(directory, row, league, season, cutoff):
    return write_isolated({"schema": "v510-match-v1", "league": league, "season": season,
                           "cutoff": cutoff, "row": row, "promotion": "NO_GO"}, directory)


def load_checkpoints(directory, league, season, cutoff):
    rows = {}
    for path in Path(directory).glob("*.json"):
        data = path.read_bytes()
        if hashlib.sha256(data).hexdigest() != path.stem:
            raise ValueError("CHECKPOINT_HASH")
        obj = json.loads(data)
        if (obj.get("schema"), obj.get("league"), obj.get("season"), obj.get("cutoff"), obj.get("promotion")) != (
            "v510-match-v1", league, season, cutoff, "NO_GO"):
            raise ValueError("CHECKPOINT_SCOPE")
        row = obj["row"]
        valid_row(row, league, date.fromisoformat(cutoff))
        key = str(row["provider_match_id"])
        if key in rows:
            raise ValueError("CHECKPOINT_DUPLICATE")
        rows[key] = row
    return rows


def collect_partition(provider, *, league, year, before, approval, pilot_rows, output):
    if not bulk_approved(approval, league):
        raise ValueError("BULK_LEAGUE_LICENSE_NOT_APPROVED")
    season = SEASONS[league][year]
    season_meta = [s for s in provider.list_seasons(league) if str(s.get("id")) == season and s.get("year") == year
                   and str(s.get("league_id")) == league]
    if len(season_meta) != 1:
        raise ValueError("SEASON_ID_NOT_VERIFIED")
    start = date(year, 7, 1)
    end = min(date(year+1, 7, 1), before)
    if end <= start:
        raise ValueError("CUTOFF_BEFORE_SEASON")
    directory = Path(output) / league / season / before.isoformat()
    existing = load_checkpoints(directory, league, season, before.isoformat())
    # Strict scope, full pagination via provider; no silent cross-season import.
    events = provider.list_events_all(league_id=league, season_id=season, status="finished",
                                      date_from=start, date_to=end-timedelta(days=1))
    matches = {}
    rejected = []
    for raw in events:
        try:
            if not isinstance(raw, dict):
                raise ValueError("EVENT_SHAPE")
            row = normalized(provider, raw, league, season, year, end)
            key = str(row["provider_match_id"])
            if key in matches and signature(matches[key]) != signature(row):
                raise ValueError("DUPLICATE_CONFLICT")
            matches.setdefault(key, row)
        except (ValueError, KeyError, TypeError) as exc:
            rejected.append({"id": str(raw.get("id")) if isinstance(raw, dict) else None,
                             "reason": str(exc)[:120]})
    if rejected:
        return {"status": "VALIDATION_BLOCKED", "league": league, "season": season,
                "rejected": rejected, "promotion": "NO_GO"}
    if not matches:
        return {"status": "EMPTY_SOURCE", "league": league, "season": season, "promotion": "NO_GO"}
    if set(existing) - set(matches):
        raise ValueError("CHECKPOINT_SOURCE_CHANGED")
    reused, fetched = 0, 0
    for key, row in sorted(matches.items()):
        if key in existing:
            if signature(existing[key]) != signature(row):
                raise ValueError("CHECKPOINT_SOURCE_CHANGED")
            continue
        if key in pilot_rows and signature(pilot_rows[key]) == signature(row):
            for field in FIELDS:
                row[field] = pilot_rows[key].get(field)
            row["technical_observed_at"] = pilot_rows[key].get("observed_at")
            reused += 1
        else:
            # A provider error stops the partition, preserving previous checkpoints.
            payload = provider.get_event_statistics(key)
            if not isinstance(payload, dict) or str(payload.get("event_id")) != key:
                raise ValueError("STATISTICS_EVENT_CONFLICT")
            row = provider.enrich_from_statistics(row, payload)
            row["technical_observed_at"] = datetime.now(ISTANBUL).isoformat()
            fetched += 1
        valid_row(row, league, end)
        save_checkpoint(directory, row, league, season, before.isoformat())
        existing[key] = row
    verified = load_checkpoints(directory, league, season, before.isoformat())
    if set(verified) != set(matches):
        raise ValueError("CHECKPOINT_READBACK")
    coverage = {field: sum(type(row.get(field)) is int for row in verified.values()) for field in FIELDS}
    coverage["regulation_verified"] = sum(row.get("regulation_verified") is True for row in verified.values())
    report = {"schema": "v510-partition-v1", "league": league, "season": season, "year": year,
              "cutoff": before.isoformat(), "license_review": approval, "source_rows": len(events),
              "unique_matches": len(verified), "coverage": coverage,
              "rows": [verified[k] for k in sorted(verified)], "promotion": "NO_GO"}
    artifact = write_isolated(report, Path(output) / "partitions")
    data = Path(artifact["path"]).read_bytes()
    if hashlib.sha256(data).hexdigest() != artifact["sha256"] or len(data) != artifact["bytes"]:
        raise ValueError("PARTITION_READBACK")
    return {"status": "ISOLATED_PARTITION_COMPLETE", "league": league, "season": season,
            "matches": len(verified), "reused_this_run": reused, "fetched_this_run": fetched,
            "coverage": coverage, "artifact": artifact, "promotion": "NO_GO"}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify-pilot", action="store_true")
    parser.add_argument("--all", action="store_true", help="Collect all nine partitions with a single shared session cap")
    parser.add_argument("--pilot-dir", type=Path, default=Path(".local/v59-pilot"))
    parser.add_argument("--output", type=Path, default=Path(".local/v510-archive"))
    parser.add_argument("--approvals", type=Path)
    parser.add_argument("--league", choices=SEASONS)
    parser.add_argument("--year", type=int, choices=(2024, 2025, 2026))
    parser.add_argument("--before", type=date.fromisoformat, default=date(2026, 12, 8))
    parser.add_argument("--max-requests", type=int, default=500)
    parser.add_argument("--allow-provider-requests", action="store_true")
    args = parser.parse_args(argv)
    if args.verify_pilot:
        print(json.dumps(verify_pilot(args.pilot_dir)[0]))
        return 0
    if not args.allow_provider_requests:
        print(json.dumps(plan()))
        return 0
    if ((args.all and (args.league or args.year)) or (not args.all and (not args.league or not args.year))
        or not args.approvals or not 1 <= args.max_requests <= 500 or args.before > datetime.now(ISTANBUL).date()):
        parser.error("explicit league, year, approvals, valid cutoff and request cap <=500 required")
    approvals = json.loads(args.approvals.read_text())
    targets = [(league, year) for year in (2026, 2025, 2024) for league in SEASONS] if args.all else [(args.league, args.year)]
    if not all(bulk_approved(approvals.get(league), league) for league, _ in targets):
        parser.error("bulk league approval missing; pilot-only approval is insufficient")
    _, pilot_rows = verify_pilot(args.pilot_dir)
    provider = BzzoiroProvider(base_url="https://sports.bzzoiro.com/api/v2/",
                               daily_request_limit=args.max_requests, cache_enabled=False,
                               requests_per_minute=30)
    try:
        results = []
        for league, year in targets:
            result = collect_partition(provider, league=league, year=year, before=args.before,
                                       approval=approvals[league], pilot_rows=pilot_rows, output=args.output)
            results.append(result)
            if result["status"] != "ISOLATED_PARTITION_COMPLETE":
                break
        if args.all:
            result = {"status": "ISOLATED_PARTITION_COMPLETE" if len(results) == len(targets) and all(x["status"] == "ISOLATED_PARTITION_COMPLETE" for x in results) else "BATCH_INCOMPLETE",
                      "results": results, "promotion": "NO_GO"}
    except ProviderFailure as exc:
        result = {"status": "PROVIDER_STOPPED_RESUMABLE", "reason": type(exc).__name__,
                  "results": results, "promotion": "NO_GO"}
    finally:
        quota = provider.quota_status()
        provider.close()
    print(json.dumps({**result, "quota": quota}))
    return 0 if result["status"] == "ISOLATED_PARTITION_COMPLETE" else 2


if __name__ == "__main__":
    raise SystemExit(main())
