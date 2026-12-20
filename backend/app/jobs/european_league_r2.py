"""Plan OpenFootball league archives and publish one explicitly approved match date."""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import date
from functools import partial
import json
import re

import httpx

from app.core.config import get_settings
from app.jobs.es_en_season_r2 import (
    BUCKET, REVISION, SEASONS as HISTORICAL_SEASONS, DownloadBudget, Source, archive_verified,
    canonical, digest, download, parse_season,
)
from app.jobs.openfootball_tr_r2_index import SOURCES as TURKISH_SOURCES
from app.storage.r2 import R2ObjectStore, parquet_bytes, parquet_rows

SEASONS = (*HISTORICAL_SEASONS, "2027-2028")
LEAGUES = ("it.1", "fr.1", "be.1", "de.bl1", "en.pl", "es.1", "tr.1")
BELGIUM_REVISION = "1166d3c9c5725aec01e1bbeaa20f6467e39ddbb8"
ITALY_REVISION = "48954d163c312aa705efacb64f771267031fe6eb"
EUROPE_REVISION = "63df627f3c87ce71708f016522ea236cf74332c3"
SOURCE_COUNTS = {
    "it.1": (380, 380, 380),
    "fr.1": (306, 306, 306),
    "be.1": (313, 240, 306),
    "de.bl1": (306, 306, 306),
    "en.pl": (380, 380, 380),
    "es.1": (380, 380, 380),
    "tr.1": (342, 306),
}
MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()
# Oldest to newest. Append only after reviewing the upstream commit ancestry,
# dataset and licence. A branch name or an R2 upload time cannot order revisions.
SOURCE_REVISIONS = {
    "football.json": (REVISION,),
    "italy": (ITALY_REVISION,),
    "europe": (EUROPE_REVISION,),
    "belgium": (BELGIUM_REVISION,),
}


def source_block(league: str, season: str) -> str | None:
    if league not in LEAGUES or season not in SEASONS:
        raise ValueError("UNSUPPORTED_SCOPE")
    if league == "tr.1" and season in ("2026-2027", "2027-2028"):
        return "BLOCKED_SOURCE_LICENSE"
    if season == "2027-2028":
        return "WAITING_FOR_SOURCE"
    return None


#: Account-holder licence approval (2026-12-20, issue #201 decision thread):
#: the Bzzoiro API Data Usage and License v4.0 covers tr.1 2026-2027; the same
#: licence already backs the archived tr.1 2024-25/2025-26 seasons. This is a
#: BZZOIRO ARCHIVE exception only. source_block stays unchanged: OpenFootball
#: TR sources, daily bulletins and every other gate keep reporting
#: BLOCKED_SOURCE_LICENSE for tr.1 2026-27/2027-28. Evidence:
#: reports/BLOCKED_SOURCE_LICENSE_TR_1_2026_2027.md + the approval recorded in
#: the issue #201 thread; discovery: reports/V10.8_season_discovery.json.
BZZOIRO_LICENSE_EXCEPTIONS = frozenset({("tr.1", "2026-2027")})


def bzzoiro_archive_allowed(league: str, season: str) -> bool:
    """Scope gate for the verified Bzzoiro v72 archive.

    True when source_block is clear, or when the account-holder-approved Bzzoiro
    licence exception covers the pair. Leagues outside the OpenFootball
    bulletin scope raise UNSUPPORTED_SCOPE from source_block; those are Bzzoiro
    licence-covered expansions gated by BZZOIRO_LEAGUE_IDS/BZZOIRO_SEASON_IDS
    membership in the caller (versioned_archive.scope), so they are allowed
    here as well.
    """
    if (league, season) in BZZOIRO_LICENSE_EXCEPTIONS:
        return True
    try:
        return source_block(league, season) is None
    except ValueError:
        return True


def source_versions(league: str, season: str) -> tuple[Source, ...]:
    if blocked := source_block(league, season):
        raise ValueError(blocked)
    year = f"{season[:4]}-{season[-2:]}"
    filename = {"de.bl1": "de.1", "en.pl": "en.1"}.get(league, league)
    repo, path = "football.json", f"{year}/{filename}.json"
    if league == "it.1" and year != "2026-27":
        repo, path = "italy", f"{year}/1-seriea.txt"
    if league == "fr.1" and year != "2024-25":
        repo, path = "europe", f"france/{year}_fr1.txt"
    if league == "be.1" and year != "2024-25":
        repo, path = "belgium", f"{year}/be1.txt"
    root = f"https://raw.githubusercontent.com/openfootball/{repo}"
    fmt = "football.txt" if path.endswith(".txt") else "football.json"
    if league == "tr.1":
        approved = TURKISH_SOURCES[season][0]
        return (Source(league, season, "openfootball", fmt, approved.SOURCE_URL,
                       approved.SOURCE_LICENSE, f"{root}/{approved.SOURCE_COMMIT}/LICENSE.md",
                       approved.SOURCE_COMMIT),)
    return tuple(Source(league, season, "openfootball", fmt, f"{root}/{revision}/{path}",
                        "CC0-1.0", f"{root}/{revision}/LICENSE.md", revision)
                 for revision in SOURCE_REVISIONS[repo])


def source_for(league: str, season: str) -> Source:
    return source_versions(league, season)[-1]


def text_matches(source: Source, raw: bytes) -> list[dict]:
    """Read the pinned Football.TXT layouts, including dates marked TBC."""
    lines = raw.decode("utf-8-sig").splitlines()
    title = {"it.1": "Serie A", "fr.1": "Ligue 1", "be.1": "Belgium First Division A"}[source.league]
    if not lines or not lines[0].startswith("= ") or title not in lines[0]:
        raise ValueError("UNEXPECTED_SOURCE_HEADER")
    rows = []
    day = round_name = None
    start_year = int(source.season[:4])
    for entry in lines[1:]:
        line = entry.strip()
        if line.startswith("▪ "):
            round_name = line[2:].removesuffix(" (datum TBC)")
            day = None
        elif line.startswith("TBC "):
            day = None
        elif match := re.fullmatch(r"(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun) (\w{3}) (\d{1,2})(?: (\d{4}))?", line):
            month = MONTHS.index(match[1]) + 1
            year = int(match[3]) if match[3] else (start_year if month >= 7 else start_year + 1)
            day = date(year, month, int(match[2])).isoformat()
        elif not line.startswith(("#", "(")):
            fixture = re.sub(r"^(?:\d{2}:\d{2}|--:--)\s+", "", line)
            score_pattern = r"(\d+)-(\d+)(?: \((\d+)-(\d+)\))?"
            if " v " in fixture:
                home, away = fixture.split(" v ")
                away = away.strip().removesuffix(" (*)")
                result = re.search(rf"\s+{score_pattern}$", away)
                if result:
                    away = away[:result.start()]
            elif result := re.search(rf"\s+{score_pattern}\s+", fixture):
                home, away = fixture[:result.start()], fixture[result.end():]
                if not re.match(r"^\d{2}:\d{2}\s", line):
                    continue
            else:
                continue
            score = {}
            if result:
                score["ft"] = [int(result[1]), int(result[2])]
                if result[3] is not None:
                    score["ht"] = [int(result[3]), int(result[4])]
            rows.append({"round": round_name, "date": day, "team1": home.strip(),
                         "team2": away.strip(), "score": score})
    return rows


def read_source(source: Source, raw: bytes) -> tuple[dict, list[dict]]:
    matches = text_matches(source, raw) if source.format == "football.txt" else json.loads(raw)["matches"]
    expected = SOURCE_COUNTS[source.league][SEASONS.index(source.season)]
    if len(matches) != expected:
        raise ValueError("SOURCE_FIXTURE_COUNT_MISMATCH")
    dated = [match for match in matches if match["date"] is not None]
    rows = parse_season(source, canonical({"matches": dated}))
    identities = {(r["date"], r["home_team"].casefold(), r["away_team"].casefold()) for r in rows}
    if len(identities) != len(rows):
        raise ValueError("DUPLICATE_MATCH_IDENTITY")
    for row in rows:
        for field in ("half_time", "regulation"):
            score = row[field]
            if score is not None and (not isinstance(score, list) or len(score) != 2
                                      or any(type(n) is not int or n < 0 for n in score)):
                raise ValueError("INVALID_SOURCE_SCORE")
    if any(match.get("score") for match in matches if match["date"] is None):
        raise ValueError("UNDATED_SOURCE_SCORE")
    return {
        "league": source.league, "season": source.season, "source": source.url,
        "licence": source.licence, "raw_sha256": digest(raw),
        "fixtures": len(matches), "dated": len(rows), "undated": len(matches) - len(rows),
        "scores": sum(r["regulation"] is not None for r in rows),
        "latest_score": max((r["date"] for r in rows if r["regulation"] is not None), default=None),
    }, rows


def prefix_for(source: Source) -> str:
    return f"season-bulk/openfootball/season={source.season}/league={source.league}/daily"


def build_day(source: Source, raw_sha: str, day: date, rows: list[dict]):
    day_rows = sorted((r for r in rows if r["date"] == day.isoformat()), key=lambda r: r["id"])
    if not day_rows:
        raise ValueError("NO_MATCHES_ON_PILOT_DATE")
    day_rows = [row if row["regulation"] is not None else {**row, "status": "FIXTURE_ONLY"}
                for row in day_rows]
    payload = parquet_bytes(day_rows)
    if parquet_rows(payload) != day_rows:
        raise ValueError("PARQUET_READBACK_MISMATCH")
    prefix = prefix_for(source)
    sha = digest(payload)
    slice_key = f"{prefix}/date={day}/slice={sha}.parquet"
    manifest = {
        "league": source.league, "season": source.season, "date": day.isoformat(),
        "source": source.url, "revision": source.revision, "raw_sha256": raw_sha,
        "licence": source.licence, "licence_url": source.licence_url,
        "row_count": len(day_rows),
        "scores": sum(r["regulation"] is not None for r in day_rows),
        "parquet_key": slice_key, "sha256": sha, "size": len(payload),
        "snapshot_id": sha,
    }
    return manifest, payload


def publish_day(store, manifest: dict, payload: bytes) -> None:
    """Publish an immutable, content-addressed daily snapshot.

    The Parquet object is written under a content-addressed key
    (``slice=<sha>.parquet``). The manifest is written under a
    content-addressed key too (``manifests/<date>/<manifest-sha>.json``),
    so new observations for the same date create a new version without
    modifying prior snapshots. `archive_verified` guarantees no overwrite.
    """
    versions = source_versions(manifest["league"], manifest["season"])
    if not any((manifest["revision"], manifest["source"], manifest["licence"], manifest["licence_url"])
               == (source.revision, source.url, source.licence, source.licence_url)
               for source in versions):
        raise ValueError("UNAPPROVED_SOURCE_REVISION")
    source = versions[-1]
    prefix = prefix_for(source)
    body = canonical(manifest)
    day = date.fromisoformat(manifest["date"])
    sha = digest(payload)
    if (sha != manifest["sha256"] or sha != manifest["snapshot_id"]
            or len(payload) != manifest["size"]
            or manifest["parquet_key"] != f"{prefix}/date={day}/slice={sha}.parquet"):
        raise ValueError("PARQUET_RECEIPT_MISMATCH")
    manifest_key = f"{prefix}/manifests/{day}/{digest(body)}.json"
    if store.head_object(manifest_key) is not None and store.get_object(manifest_key) != body:
        raise ValueError("R2_MANIFEST_CONFLICT")
    archive_verified(store, manifest["parquet_key"], payload, "application/vnd.apache.parquet",
                     rows=manifest["row_count"])
    archive_verified(store, manifest_key, body, "application/json")


def execute(*, scope=None, approval=None, fetcher=None, store_factory=R2ObjectStore):
    if approval and scope is None:
        raise ValueError("SINGLE_PILOT_SCOPE_REQUIRED")
    with httpx.Client(trust_env=False) as client:
        fetch = fetcher or partial(download, client=client, budget=DownloadBudget(remaining_attempts=28))
        if scope is None:
            reports = []
            for league in LEAGUES:
                for season in SEASONS:
                    if blocked := source_block(league, season):
                        reports.append({"league": league, "season": season, "status": blocked})
                        continue
                    source = source_for(league, season)
                    report, rows = read_source(source, fetch(source))
                    counts = Counter(r["date"] for r in rows)
                    for day, count in counts.items():
                        manifest, _ = build_day(source, report["raw_sha256"], date.fromisoformat(day), rows)
                        if manifest["row_count"] != count:
                            raise ValueError("PARQUET_ROW_COUNT_MISMATCH")
                    reports.append({**report, "daily_partitions": len(counts)})
            return {"status": "DRY_RUN_VALIDATED", "seasons": reports, "r2": "NOT_ACCESSED"}

        league, season, day = scope
        source = source_for(league, season)
        report, rows = read_source(source, fetch(source))
        manifest, payload = build_day(source, report["raw_sha256"], day, rows)
        token = f"APPROVE_R2_DAY:{league}:{season}:{day}:{digest(canonical(manifest))}"
        if not approval:
            return {"status": "DRY_RUN_VALIDATED", "pilot": manifest, "approval_token": token,
                    "r2": "NOT_ACCESSED"}
        if approval != token:
            raise ValueError("PILOT_APPROVAL_MISMATCH")
        if get_settings().r2_bucket != BUCKET:
            raise ValueError("R2_BUCKET_MISMATCH")
        store = store_factory()
        try:
            if store.bucket != BUCKET:
                raise ValueError("R2_BUCKET_MISMATCH")
            publish_day(store, manifest, payload)
        finally:
            close = getattr(getattr(store, "client", None), "close", None)
            if callable(close):
                close()
        return {"status": "R2_PILOT_VERIFIED", "pilot": manifest}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--league", choices=LEAGUES)
    parser.add_argument("--season", choices=SEASONS)
    parser.add_argument("--date", type=date.fromisoformat)
    parser.add_argument("--approval")
    args = parser.parse_args()
    scope = (args.league, args.season, args.date)
    if any(scope) and not all(scope):
        parser.error("--league, --season and --date must be supplied together")
    print(json.dumps(execute(scope=scope if all(scope) else None, approval=args.approval), indent=2))


if __name__ == "__main__":
    main()
