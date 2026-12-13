"""Read-only domestic archive context for a selected European fixture.

No provider requests, fixture verification, predictions, or storage writes.
Current descriptive observations are not represented as historical pre-match evidence.
"""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

from fastapi import HTTPException

from app.analysis import advanced_match_analysis as engine
from app.analysis.r2_match_analysis import ISTANBUL, available_seasons, deduplicate, team_key
from app.api.r2_match_analysis import load
from app.core.config import get_settings
from app.jobs.v6_final import ALIASES
from app.archive.team_identity import VERIFIED_TEAM_IDS, resolve_verified_team_id


def _identity(name):
    matches = {(league, pid) for (league, alias), pid in VERIFIED_TEAM_IDS.items()
               if not league.startswith("uefa.") and alias == team_key(name)}
    return next(iter(matches)) if len(matches) == 1 else None


def _read_league(league, season):
    rows, issues = [], []
    for item in reversed(available_seasons(league)):
        if item > season:
            continue
        try:
            rows.extend(load(league, item))
        except HTTPException as exc:
            if exc.status_code != 503:
                raise
            issues.append({"league": league, "season": item, "reason": "ARCHIVE_UNAVAILABLE"})
    return deduplicate(rows), issues


def cup_archive_analysis(selection, now, scope, last):
    league, season, day, home, away, match_id = selection
    prefix = "fixture:openligadb:"
    if not match_id or not match_id.startswith(prefix) or not match_id[len(prefix):].isdecimal():
        raise HTTPException(422, detail="INVALID_COMPARISON_SCOPE")
    if last not in engine.WINDOWS:
        raise HTTPException(422, detail="UNSUPPORTED_FORM_WINDOW")

    targets = {home: _identity(home), away: _identity(away)}
    issues = [{"team": name, "reason": "UNRESOLVED_TEAM_IDENTITY"}
              for name, identity in targets.items() if identity is None]
    european_rows = []
    if scope != "domestic" and getattr(get_settings(), "v6_cc0_reader_enabled", False):
        start_year = int(season[:4])
        for year in range(start_year, 2019, -1):
            cup_season = f"{year}-{year + 1}"
            try:
                history = load(league, cup_season, staged_scope=True)
            except HTTPException as exc:
                if exc.status_code == 503:
                    issues.append({"league": league, "season": cup_season, "reason": "ARCHIVE_UNAVAILABLE"})
                elif exc.status_code != 422:
                    raise
                continue
            for row in history:
                if row.get("archive_evidence") != "CC0_SOURCE_REPORTED" or row["date"] >= day.isoformat():
                    continue
                copy = dict(row)
                matched = False
                for name in (home, away):
                    alias = ALIASES.get(name)
                    variants = {team_key(name), *(team_key(x) for x in (alias[1] if alias else ()))}
                    for side in ("home_team", "away_team"):
                        if team_key(row[side]) in variants:
                            copy[side] = name
                            matched = True
                if matched:
                    european_rows.append(copy)
        european_rows = deduplicate(european_rows)

    rows = []
    if scope != "european":
        leagues = sorted({identity[0] for identity in targets.values() if identity})
        with ThreadPoolExecutor(max_workers=2) as pool:
            for history, unavailable in pool.map(lambda lg: _read_league(lg, season), leagues):
                issues.extend(unavailable)
                for row in history:
                    if row["date"] >= day.isoformat():
                        continue
                    if row.get("regulation") is None or row.get("observed_at") is None:
                        continue
                    # Only explicit, league-scoped crosswalk identities are eligible.
                    sides = {side: resolve_verified_team_id(row.get("league"), row[side + "_team"],
                                                           row.get(side + "_provider_team_id"))
                             for side in ("home", "away")}
                    copy = dict(row)
                    matched = False
                    for name, identity in targets.items():
                        if identity and identity[0] == row.get("league"):
                            for side, pid in sides.items():
                                if pid == identity[1]:
                                    copy[side + "_team"] = name
                                    matched = True
                    if matched:
                        rows.append(copy)

    report = engine.compare(rows, home, away, now, False, last)
    for team in report["teams"]:
        team["domestic_matches"] = team["coverage"]["eligible"]
        team["european_matches"] = 0
        descriptive = (engine.cc0_descriptive_profile(european_rows, team["team"], now, last)
                       if european_rows else None)
        team["european_history_status"] = "SOURCE_REPORTED" if descriptive else "NOT_AVAILABLE"
        if descriptive is not None:
            team["european_reported_matches"] = descriptive["source_reported_matches"]
            team["cc0_european_descriptive"] = descriptive
        team["domestic_league"] = targets[team["team"]][0] if targets[team["team"]] else None
    # Source-reported cup scores are descriptive; the active fixture has not been reverified.
    return {**report, "league": league, "season": season, "scope": scope,
            "cutoff": now.isoformat(), "mode": "current",
            "model_version": "cup-r2-context-v1", "analysis_delivery": "COMPUTED",
            "generated_at": datetime.now(ISTANBUL).isoformat(),
            "match": {"id": match_id, "date": day.isoformat(), "home_team": home,
                      "away_team": away, "kickoff_time": None},
            "european_history_status": "SOURCE_REPORTED" if european_rows else "NOT_AVAILABLE",
            "archive_issues": issues, "partial": bool(issues),
            "source_evidence": {"archive": "VERIFIED_R2_SOURCE_REPORTED",
                                "fixture_verification": "NOT_PERFORMED"},
            "limitations": ([] if european_rows else ["DOMESTIC_ARCHIVE_ONLY", "UEFA_HISTORY_NOT_AVAILABLE"])
                           + ["CURRENT_DESCRIPTIVE_NOT_PREMATCH", "FIXTURE_NOT_REVERIFIED"],
            "ai_commentary": None}
