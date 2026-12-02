"""V3 daily comparisons, experimental probabilities and evidence-gated evaluation."""
from datetime import date, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query

from app.analysis import advanced_match_analysis as descriptive
from app.analysis import daily_prediction as model
from app.api.analysis_technical import attach_team_metrics
from app.analysis.r2_match_analysis import ISTANBUL, LEAGUES, cutoff_at, team_key
from app.api.r2_match_analysis import load
from app.jobs.european_league_r2 import SEASONS, source_block

router = APIRouter(prefix="/analysis/v3", tags=["Daily match analysis V3"])
Team = Annotated[str, Query(min_length=1, max_length=150)]


def scope(league: str, season: str):
    if league not in LEAGUES or season not in SEASONS:
        raise HTTPException(422, detail="UNSUPPORTED_ARCHIVE_SCOPE")
    if blocked := source_block(league, season):
        raise HTTPException(422, detail=blocked)
    return league, season


def match_scope(
    scope_key: Annotated[tuple[str, str], Depends(scope)],
    day: date,
    home_team: Team,
    away_team: Team,
    match_id: Annotated[str | None, Query(min_length=1, max_length=200)] = None,
):
    league, season = scope_key
    if not date(int(season[:4]), 7, 1) <= day < date(int(season[-4:]), 7, 1):
        raise HTTPException(422, detail="MATCH_OUTSIDE_SEASON")
    home, away = team_key(home_team), team_key(away_team)
    if not home or not away or home == away:
        raise HTTPException(422, detail="INVALID_COMPARISON_SCOPE")
    rows = load(league, season)
    matches = [row for row in rows if row["date"] == day.isoformat()
               and (match_id is None or row["id"] == match_id)
               and team_key(row["home_team"]) == home and team_key(row["away_team"]) == away]
    if len(matches) != 1:
        raise HTTPException(404, detail="VERIFIED_FIXTURE_NOT_FOUND")
    return league, season, rows, matches[0]


MatchScope = Annotated[tuple, Depends(match_scope)]


def context(league, season, match, cutoff, *, history=()):
    observations = [row["observed_at"] for row in history if row["observed_at"] is not None]
    return {
        "league": league, "season": season,
        "match": {**{key: match[key] for key in ("id", "date", "home_team", "away_team")},
                  "kickoff_time": None, "kickoff_status": "UNKNOWN"},
        "model_version": model.VERSION, "observation_cutoff": cutoff.isoformat(),
        "source_evidence": {
            "archive": "VERIFIED_R2_SOURCE_REPORTED",
            "fixture_source_url": match.get("source_url"),
            "fixture_observed_at": match["observed_at"].isoformat() if match["observed_at"] else None,
            "latest_input_observation": max(observations).isoformat() if observations else None,
            "input_source_urls": sorted({row["source_url"] for row in history if row.get("source_url")}),
        },
    }


@router.get("/daily-match")
def daily_match(selected: MatchScope, include_technical: bool = False):
    league, season, rows, match = selected
    now = datetime.now(ISTANBUL)
    history = [row for row in rows if row["date"] < match["date"] and row["id"] != match["id"]]
    used = model.known_before(history, match, now, require_evidence=False)
    report = descriptive.compare(history, match["home_team"], match["away_team"], now, False, 10)
    if include_technical:
        attach_team_metrics(report["teams"], league, season, min(now, cutoff_at(date.fromisoformat(match["date"]))))
    return {**context(league, season, match, now, history=used), **report,
            "cutoff": now.isoformat(), "mode": "current", "sample_size": len(used),
            "limitations": ["DESCRIPTIVE_CURRENT_SNAPSHOT", "KICKOFF_UNKNOWN", "SELECTED_SEASON_ONLY"]}


@router.get("/probabilities")
def probabilities(selected: MatchScope, mode: Literal["current", "historical"] = "current"):
    league, season, rows, match = selected
    now = datetime.now(ISTANBUL)
    day = date.fromisoformat(match["date"])
    cutoff = min(now, cutoff_at(day))
    report = {**context(league, season, match, cutoff), "model_parameters": model.PARAMETERS,
              "mode": mode, "publication_status": "UNPUBLISHED", "probability_unit": "PERCENT",
              "sample_size": None, "limitations": ["KICKOFF_UNKNOWN", "NOT_CALIBRATED", "SELECTED_SEASON_ONLY"]}
    # Date-only records cannot prove kickoff. A future-date preview is explicitly unpublished.
    if mode == "historical" or day <= now.date() or match["regulation"] is not None:
        return {**report, "status": "INSUFFICIENT_TEMPORAL_EVIDENCE"}
    history = model.known_before(rows, match, cutoff, require_evidence=True)
    coverage, means = model.fit(history, match)
    report.update(context(league, season, match, cutoff, history=history), sample_size=coverage)
    if means is None:
        relaxed, relaxed_means = model.fit(model.known_before(rows, match, cutoff, require_evidence=False), match)
        return {**report, "status": "INSUFFICIENT_TEMPORAL_EVIDENCE" if relaxed_means else "INSUFFICIENT_DATA",
                "candidate_sample_size": relaxed}
    markets = model.market_probabilities(*means)
    return {**report, "status": "EXPERIMENTAL_PREVIEW", "expected_goals": dict(zip(("home", "away"), means)),
            "probabilities": model.percent_markets(markets)}


@router.get("/model-evaluation")
def model_evaluation(scope_key: Annotated[tuple[str, str], Depends(scope)]):
    league, season = scope_key
    rows = load(league, season)
    now = datetime.now(ISTANBUL)
    targets = [row for row in rows if row["date"] < now.date().isoformat() and row["regulation"] is not None]
    # Production has no certified V3 publication ledger. Legacy paper predictions are a different model.
    result = model.evaluate(rows, targets=[row["id"] for row in targets], publications=[])
    return {**result, "league": league, "season": season, "match": None,
            "model_version": model.VERSION, "observation_cutoff": now.isoformat(),
            "sample_size": len(targets), "publications": [],
            "source_evidence": {"archive": "VERIFIED_R2_SOURCE_REPORTED", "publication_ledger": "NOT_CONFIGURED"},
            "excluded": {**result["excluded"], "KICKOFF_UNKNOWN": len(targets)},
            "limitations": ["EXCLUSION_REASONS_OVERLAP", "NO_VERIFIED_PREMATCH_PUBLICATIONS", "KICKOFF_UNKNOWN"]}
