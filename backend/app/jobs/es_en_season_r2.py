"""Immutable, score-only La Liga/EPL season archives. No SQL, odds, statistics or workers.

Default command is read-only dry-run. Live mode requires an explicit scoped
approval and a correctly configured R2 bucket. Never edits Bundesliga objects.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
from datetime import date
import hashlib
import json
from uuid import uuid5, NAMESPACE_URL
import unicodedata

import httpx

from app.core.config import get_settings
from app.storage.r2 import R2ObjectStore, parquet_bytes, parquet_rows

BUCKET = "sdfgdsgdg"
REVISION = "e6744429ee395bc86f247348c6184bb08d4eb361"
CUTOFF = date(2026, 11, 28)
APPROVAL = "ARCHIVE_ES_EN_2024_2027_R2_ONLY"
LEAGUES = {"es.1": "La Liga", "en.pl": "Premier League"}
FILES = {"es.1": "es.1.json", "en.pl": "en.1.json"}
SEASONS = ("2024-2025", "2025-2026", "2026-2027")
SLICE_LEAGUES = {"de.bl1": "Bundesliga", "es.1": "La Liga", "en.pl": "Premier League"}
SLICE_FILES = {"de.bl1": "de.1.json", "es.1": "es.1.json", "en.pl": "en.1.json"}
SLICE_CUTOFF = date(2026, 11, 28)
SLICE_APPROVAL = "ARCHIVE_ES_EN_DE_2026_27_SLICES_R2_ONLY"
# First live pilot scope: one league, one slice date only.
PILOT_LEAGUE = "en.pl"
PILOT_SEASON = "2026-2027"
PILOT_OBJECTS_MAX = 2  # slice parquet + slice manifest per date

@dataclass(frozen=True)
class Source:
    league: str
    season: str
    provider: str
    format: str
    url: str
    licence: str
    licence_url: str
    revision: str


@dataclass
class DownloadBudget:
    remaining_attempts: int = 6
    remaining_bytes: int = 12 * 1024 * 1024


def download(source: Source, client, budget: DownloadBudget, *, timeout_seconds=15) -> bytes:
    if budget.remaining_attempts <= 0:
        raise ValueError("SOURCE_DOWNLOAD_BUDGET")
    budget.remaining_attempts -= 1
    with client.stream("GET", source.url, follow_redirects=False,
                       timeout=httpx.Timeout(timeout_seconds, connect=min(5, timeout_seconds))) as response:
        response.raise_for_status()
        data = bytearray()
        for chunk in response.iter_bytes(64 * 1024):
            budget.remaining_bytes -= len(chunk)
            if budget.remaining_bytes < 0 or len(data) + len(chunk) > 2 * 1024 * 1024:
                raise ValueError("SOURCE_SIZE_LIMIT")
            data.extend(chunk)
    return bytes(data)


def _name(value: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


def parse_season(source: Source, raw: bytes) -> list[dict]:
    result = []
    for match in json.loads(raw)["matches"]:
        day = date.fromisoformat(match["date"])
        if not date(int(source.season[:4]), 7, 1) <= day < date(int(source.season[-4:]), 7, 1):
            raise ValueError("FIXTURE_OUTSIDE_SEASON")
        home, away = match["team1"], match["team2"]
        if not isinstance(home, str) or not isinstance(away, str) or not home.strip() or not away.strip() or _name(home) == _name(away):
            raise ValueError("INVALID_TEAM_IDENTITY")
        if not isinstance(match["round"], str) or not match["round"].strip():
            raise ValueError("INVALID_ROUND")
        scores = match.get("score")
        if not isinstance(scores, dict):
            scores = {}
        identity = "|".join((match["round"], _name(home), _name(away)))
        value = lambda suffix: str(uuid5(NAMESPACE_URL, suffix))
        row = {
            "id": value(f"ma-analiz/season/{source.league}/{source.season}/{source.provider}/{identity}"),
            "league": source.league, "season": source.season, "provider": source.provider,
            "source_match_id": identity, "home_team": home, "away_team": away,
            "home_team_id": value(f"ma-analiz/team/{source.provider}/{_name(home)}"),
            "away_team_id": value(f"ma-analiz/team/{source.provider}/{_name(away)}"),
            "date": day.isoformat(), "kickoff_utc": None, "stage": "DOMESTIC_LEAGUE",
            "round": match["round"], "tie_id": None, "leg": None,
            "status": "FINISHED" if scores.get("ft") is not None else "FIXTURE_ONLY",
            "half_time": scores.get("ht"), "regulation": scores.get("ft"),
            "extra_time": None, "penalties": None,
            "verification": "SOURCE_REPORTED", "odds_status": "ODDS_UNAVAILABLE",
            "licence": source.licence, "licence_url": source.licence_url, "source_url": source.url,
        }
        result.append(row)
    if len({r["id"] for r in result}) != len(result):
        raise ValueError("DUPLICATE_SOURCE_IDENTITY")
    return result


def archive_verified(store, key, payload, content_type, *, rows=None):
    checksum = digest(payload)
    head = store.head_object(key)
    if head is None:
        try:
            store.put_object_if_absent(key, payload, content_type=content_type,
                                       metadata={"sha256": checksum})
        except FileExistsError:
            pass
    head = store.head_object(key)
    if head is None or head.size != len(payload) or (head.metadata or {}).get("sha256") != checksum:
        raise ValueError("R2_ARCHIVE_RECEIPT_MISMATCH")
    body = store.get_object(key)
    if digest(body) != checksum:
        raise ValueError("R2_ARCHIVE_SHA256_MISMATCH")
    if rows is not None and len(parquet_rows(body)) != rows:
        raise ValueError("R2_ARCHIVE_ROW_COUNT_MISMATCH")
    return {"key": key, "sha256": checksum, "size": len(payload)}



def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def canonical(data: dict) -> bytes:
    return json.dumps(data, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()


def source_for(league: str, season: str) -> Source:
    if league not in LEAGUES or season not in SEASONS:
        raise ValueError("UNSUPPORTED_SCOPE")
    year = f"{season[:4]}-{season[-2:]}"
    root = f"https://raw.githubusercontent.com/openfootball/football.json/{REVISION}"
    return Source(league, season, "openfootball", "football.json",
                  f"{root}/{year}/{FILES[league]}", "CC0-1.0",
                  f"{root}/LICENSE.md", REVISION)


def slice_source_for(league: str, season: str) -> Source:
    if league not in SLICE_LEAGUES or season not in SEASONS:
        raise ValueError("UNSUPPORTED_SCOPE")
    year = f"{season[:4]}-{season[-2:]}"
    root = f"https://raw.githubusercontent.com/openfootball/football.json/{REVISION}"
    return Source(league, season, "openfootball", "football.json",
                  f"{root}/{year}/{SLICE_FILES[league]}", "CC0-1.0",
                  f"{root}/LICENSE.md", REVISION)


def prepare(league: str, season: str, raw: bytes):
    source = source_for(league, season)
    source_rows = json.loads(raw).get("matches")
    if not isinstance(source_rows, list) or len(source_rows) != 380:
        raise ValueError("SOURCE_EXPECTED_380_FIXTURES")
    rows = parse_season(source, raw)
    if len(rows) != 380:
        raise ValueError("PARSE_COUNT_MISMATCH")
    rows = [r for r in rows if r["date"] <= CUTOFF.isoformat()]
    for row in rows:
        if row["league"] != league or row["season"] != season or row["provider"] != "openfootball":
            raise ValueError("ROW_SCOPE_MISMATCH")
        for field in ("half_time", "regulation"):
            value = row[field]
            if value is not None and (not isinstance(value, list) or len(value) != 2
                                      or any(type(n) is not int or n < 0 for n in value)):
                raise ValueError("INVALID_SOURCE_SCORE")
        if row["regulation"] is None:
            row["status"] = "UNKNOWN"
    identities = [(r["date"], r["home_team"].casefold(), r["away_team"].casefold()) for r in rows]
    if len(identities) != len(set(identities)) or len({r["id"] for r in rows}) != len(rows):
        raise ValueError("DUPLICATE_MATCH_IDENTITY")
    if not rows:
        raise ValueError("NO_MATCHES_IN_SCOPE")
    parquet = parquet_bytes(rows)
    if parquet_rows(parquet) != rows:
        raise ValueError("PARQUET_READBACK_MISMATCH")
    prefix = f"season-bulk/openfootball/season={season}/league={league}"
    raw_receipt = {"key": f"{prefix}/raw/{digest(raw)}.json", "sha256": digest(raw), "size": len(raw)}
    parquet_receipt = {"key": f"{prefix}/matches/{digest(parquet)}.parquet",
                       "sha256": digest(parquet), "size": len(parquet), "row_count": len(rows)}
    manifest = canonical({
        "league": league, "season": season, "source": source.url,
        "revision": REVISION, "licence": source.licence, "licence_url": source.licence_url,
        "cutoff": CUTOFF.isoformat(), "matches": len(rows),
        "scores": sum(r["regulation"] is not None for r in rows),
        "score_verification": "SOURCE_REPORTED", "raw": raw_receipt, "parquet": parquet_receipt,
        "odds": 0, "statistics": "NOT_INCLUDED", "postgresql": "NOT_USED",
    })
    objects = [(raw_receipt["key"], raw, "application/json"),
               (parquet_receipt["key"], parquet, "application/vnd.apache.parquet"),
               (f"{prefix}/manifests/{digest(manifest)}.json", manifest, "application/json")]
    return {"league": league, "season": season, "matches": len(rows),
            "scores": sum(r["regulation"] is not None for r in rows),
            "unknown_scores": sum(r["regulation"] is None for r in rows),
            "raw_sha256": digest(raw), "objects": len(objects)}, objects


def slice_key(league: str, season: str, day: date) -> str:
    """Content-addressed, immutable key for a post-cutoff matchday slice."""
    return ("season-bulk/openfootball/season={season}/league={league}/"
            "date={day}/slice={sha}.parquet").format(
        season=season, league=league, day=day.isoformat(), sha="")


def prepare_slices(league: str, season: str, raw: bytes) -> tuple[dict, list[tuple]]:
    """Prepare post-cutoff fixtures as immutable per-date slices.

    Only matches after SLICE_CUTOFF (2026-11-28) are included. Each date
    becomes a separate, content-addressed Parquet object with SHA-256
    metadata and readback verification. Existing objects are never touched.
    """
    source = slice_source_for(league, season)
    source_rows = json.loads(raw).get("matches")
    if not isinstance(source_rows, list) or not source_rows:
        raise ValueError("SOURCE_EXPECTED_NON_EMPTY_FIXTURES")
    if league == "de.bl1" and len(source_rows) != 306:
        raise ValueError("SOURCE_EXPECTED_NON_EMPTY_FIXTURES")
    if league != "de.bl1" and len(source_rows) != 380:
        raise ValueError("SOURCE_EXPECTED_NON_EMPTY_FIXTURES")
    rows = parse_season(source, raw)
    if league == "de.bl1":
        if len(rows) != 306:
            raise ValueError("PARSE_COUNT_MISMATCH")
    elif len(rows) != 380:
        raise ValueError("PARSE_COUNT_MISMATCH")
    # Post-cutoff slices only: fixtures after the existing archive cutoff.
    slice_rows = [r for r in rows if r["date"] > SLICE_CUTOFF.isoformat()]
    if not slice_rows:
        return {"league": league, "season": season, "slice_dates": [],
                "total_matches": 0, "total_slices": 0,
                "raw_sha256": digest(raw)}, []
    # Group by date for immutable per-matchday partitions.
    by_date: dict[str, list[dict]] = {}
    for r in slice_rows:
        by_date.setdefault(r["date"], []).append(r)
    reports = []
    artifacts = []
    for day_str in sorted(by_date):
        day_rows = by_date[day_str]
        day_rows.sort(key=lambda r: (r["id"],))
        parquet = parquet_bytes(day_rows)
        if parquet_rows(parquet) != day_rows:
            raise ValueError("PARQUET_READBACK_MISMATCH")
        checksum = digest(parquet)
        key = ("season-bulk/openfootball/season={season}/league={league}/"
               "date={day}/slice={sha}.parquet").format(
            season=season, league=league, day=day_str, sha=checksum)
        raw_receipt = {"key": key, "sha256": checksum, "size": len(parquet)}
        manifest = canonical({
            "league": league, "season": season, "source": source.url,
            "revision": REVISION, "licence": source.licence,
            "licence_url": source.licence_url,
            "slice_date": day_str, "cutoff": SLICE_CUTOFF.isoformat(),
            "matches": len(day_rows),
            "scores": sum(r["regulation"] is not None for r in day_rows),
            "score_verification": "SOURCE_REPORTED", "raw": raw_receipt,
            "odds": 0, "statistics": "NOT_INCLUDED", "postgresql": "NOT_USED",
        })
        objects = [(key, parquet, "application/vnd.apache.parquet", len(day_rows)),
                   (f"{key.rsplit('/', 1)[0]}/manifests/{digest(manifest)}.json",
                    manifest, "application/json", len(day_rows))]
        reports.append({"league": league, "season": season, "slice_date": day_str,
                        "matches": len(day_rows), "scores": sum(
                            r["regulation"] is not None for r in day_rows),
                        "unknown_scores": sum(r["regulation"] is None for r in day_rows),
                        "sha256": checksum, "objects": len(objects)})
        artifacts.extend(objects)
    return {"league": league, "season": season, "slice_dates": sorted(by_date),
            "total_matches": len(slice_rows), "total_slices": len(by_date),
            "raw_sha256": digest(raw)}, artifacts


def execute(*, live=False, approval="", fetcher=None, store_factory=R2ObjectStore, slices=False, pilot_date=None):
    if slices:
        if live and approval != SLICE_APPROVAL:
            raise ValueError("LIVE_APPROVAL_REQUIRED")
        if not live and approval:
            raise ValueError("DRY_RUN_APPROVAL_CONFLICT")
        # First live pilot: single league, single season, single date only.
        pilot_leagues = {PILOT_LEAGUE} if live else set(SLICE_LEAGUES)
        pilot_seasons = {PILOT_SEASON} if live else set(SEASONS)
        if live and not pilot_date:
            raise ValueError("PILOT_DATE_REQUIRED_FOR_LIVE")
        pilot_dates = {pilot_date} if (live and pilot_date) else None
        reports, artifacts = [], []
        if fetcher is None:
            with httpx.Client(trust_env=False) as client:
                budget = DownloadBudget(remaining_attempts=len(pilot_leagues) * 3,
                                        remaining_bytes=12 * 1024 * 1024)
                for league in pilot_leagues:
                    for season in pilot_seasons:
                        source = slice_source_for(league, season)
                        report, objects = prepare_slices(league, season,
                                                         download(source, client, budget))
                        reports.append(report)
                        artifacts.extend(objects)
        else:
            for league in pilot_leagues:
                for season in pilot_seasons:
                    source = slice_source_for(league, season)
                    report, objects = prepare_slices(league, season,
                                                     fetcher(source))
                    reports.append(report)
                    artifacts.extend(objects)
        # Filter to pilot date for live mode.
        if live and pilot_dates is not None:
            filtered_reports = []
            filtered_artifacts = []
            for report in reports:
                report_dates = set(report.get("slice_dates", []))
                if report_dates & pilot_dates:
                    filtered_reports.append(report)
            for obj in artifacts:
                key = obj[0]
                for date_str in pilot_dates:
                    if f"/date={date_str}/" in key:
                        filtered_artifacts.append(obj)
                        break
            if len(filtered_reports) != 1:
                raise ValueError("PILOT_MUST_SELECT_EXACTLY_ONE_DATE")
            if len(filtered_artifacts) > PILOT_OBJECTS_MAX:
                raise ValueError("PILOT_TOO_MANY_OBJECTS")
            reports = filtered_reports
            artifacts = filtered_artifacts
        if not live:
            total = sum(r["total_matches"] for r in reports)
            return {"status": "DRY_RUN_VALIDATED", "slices": reports,
                    "objects_planned": len(artifacts), "total_slice_matches": total,
                    "r2": "NOT_ACCESSED", "postgresql": "NOT_USED",
                    "odds_api_credits": 0}
        if get_settings().r2_bucket != BUCKET:
            raise ValueError("R2_BUCKET_MISMATCH")
        store = store_factory()
        try:
            if store.bucket != BUCKET:
                raise ValueError("R2_BUCKET_MISMATCH")
            existing = 0
            for key, body, _, _ in artifacts:
                info = store.head_object(key)
                if info is not None:
                    if info.size != len(body) or (info.metadata or {}).get("sha256") != digest(body) or store.get_object(key) != body:
                        raise ValueError("R2_OBJECT_CONFLICT")
                    existing += 1
            for key, body, content_type, match_count in artifacts:
                checksum = digest(body)
                head = store.head_object(key)
                if head is None:
                    try:
                        store.put_object_if_absent(key, body, content_type=content_type,
                                                   metadata={"sha256": checksum,
                                                           "row-count": str(match_count),
                                                           "archive-key": key})
                    except FileExistsError:
                        pass
                head = store.head_object(key)
                if head is None or head.size != len(body) or (head.metadata or {}).get("sha256") != checksum:
                    raise ValueError("R2_SLICE_RECEIPT_MISMATCH")
                if (head.metadata or {}).get("row-count") != str(match_count):
                    raise ValueError("R2_SLICE_ROW_COUNT_METADATA_MISMATCH")
                if (head.metadata or {}).get("archive-key") != key:
                    raise ValueError("R2_SLICE_ARCHIVE_KEY_METADATA_MISMATCH")
                actual = store.get_object(key)
                if digest(actual) != checksum:
                    raise ValueError("R2_SLICE_SHA256_MISMATCH")
                if content_type == "application/vnd.apache.parquet":
                    rows = parquet_rows(actual)
                    if len(rows) != match_count:
                        raise ValueError("R2_SLICE_ROW_COUNT_MISMATCH")
            return {"status": "R2_SLICE_VERIFIED", "slices": reports,
                    "objects_verified": len(artifacts),
                    "previously_existing": existing,
                    "postgresql": "NOT_USED", "odds_api_credits": 0}
        finally:
            close = getattr(getattr(store, "client", None), "close", None)
            if callable(close):
                close()
    if live and approval != APPROVAL:
        raise ValueError("LIVE_APPROVAL_REQUIRED")
    if not live and approval:
        raise ValueError("DRY_RUN_APPROVAL_CONFLICT")
    reports, artifacts = [], []
    if fetcher is None:
        with httpx.Client(trust_env=False) as client:
            budget = DownloadBudget(remaining_attempts=18, remaining_bytes=12 * 1024 * 1024)
            for league in LEAGUES:
                for season in SEASONS:
                    source = source_for(league, season)
                    report, objects = prepare(league, season, download(source, client, budget))
                    reports.append(report)
                    artifacts.extend(objects)
    else:
        for league in LEAGUES:
            for season in SEASONS:
                report, objects = prepare(league, season, fetcher(source_for(league, season)))
                reports.append(report)
                artifacts.extend(objects)
    # All six data files must pass before a store is opened or any object is written.
    if not live:
        return {"status": "DRY_RUN_VALIDATED", "seasons": reports,
                "objects_planned": len(artifacts), "r2": "NOT_ACCESSED",
                "postgresql": "NOT_USED", "odds_api_credits": 0}
    if get_settings().r2_bucket != BUCKET:
        raise ValueError("R2_BUCKET_MISMATCH")
    store = store_factory()
    try:
        if store.bucket != BUCKET:
            raise ValueError("R2_BUCKET_MISMATCH")
        # Reject every conflicting object before the first potential write.
        existing = 0
        for key, body, _ in artifacts:
            info = store.head_object(key)
            if info is not None:
                if info.size != len(body) or (info.metadata or {}).get("sha256") != digest(body) or store.get_object(key) != body:
                    raise ValueError("R2_OBJECT_CONFLICT")
                existing += 1
        for key, body, content_type in artifacts:
            archive_verified(store, key, body, content_type,
                             rows=next((report["matches"] for report in reports
                                       if key.startswith(f"season-bulk/openfootball/season={report['season']}/league={report['league']}/matches/")), None))
        return {"status": "R2_ARCHIVE_VERIFIED", "seasons": reports, "objects_verified": len(artifacts),
                "previously_existing": existing, "postgresql": "NOT_USED", "odds_api_credits": 0}
    finally:
        close = getattr(getattr(store, "client", None), "close", None)
        if callable(close):
            close()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--approval", default="")
    parser.add_argument("--slices", action="store_true",
                        help="Post-cutoff fixture slices only (immutable date-partitioned objects)")
    parser.add_argument("--pilot-date", default="",
                        help="Single ISO date for live pilot (e.g. 2026-11-29)")
    args = parser.parse_args(argv)
    try:
        result = execute(live=args.live, approval=args.approval, slices=args.slices,
                         pilot_date=args.pilot_date or None)
    except Exception:
        print(json.dumps({"status": "BLOCKED", "reason": "SOURCE_OR_ARCHIVE_PREFLIGHT_FAILED"}))
        return 1
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
