"""GET-only statistical analysis backed by the shared verified archive reader."""
from dataclasses import dataclass
from datetime import date, datetime
import json
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query

from app.analysis import advanced_match_analysis as engine
from app.api.analysis_technical import attach_team_metrics, technical_seasons
from app.analysis.r2_match_analysis import ISTANBUL, LEAGUES, available_seasons, deduplicate, team_key
from app.api.r2_match_analysis import load
from app.core.config import get_settings
from app.jobs.european_league_r2 import SEASONS, source_block

router = APIRouter(prefix="/analysis/v2", tags=["Advanced R2 match analysis"])
Team = Annotated[str, Query(min_length=1, max_length=150)]


@dataclass
class Scope:
    rows: list
    mode: str
    cutoff: datetime
    last: int
    league: str = ""
    season: str = ""

    def resolve_team(self, name):
        for row in self.rows:
            for field in ("home_team", "away_team"):
                if team_key(row[field]) == team_key(name):
                    return row[field]
        raise HTTPException(422, detail="UNKNOWN_ARCHIVE_TEAM")

    def metadata(self):
        season_start = self.season[:4] + ("-01-01" if len(self.season) == 4 else "-07-01") if self.season else ""
        current_season_scored = sum(
            1 for r in self.rows
            if r.get("regulation") is not None and (not season_start or r["date"] >= season_start)
        )
        return {
            "mode": self.mode,
            "cutoff": self.cutoff.isoformat(),
            "source": ("CC0_SOURCE_REPORTED" if self.rows and all(
                row.get("archive_evidence") == "CC0_SOURCE_REPORTED" for row in self.rows
            ) else "VERIFIED_R2_SOURCE_REPORTED"),
            "minimum_matches": engine.MINIMUM,
            "current_season_matches": current_season_scored,
            "current_season_status": "AVAILABLE" if current_season_scored > 0 else "STALE_NO_CURRENT_SEASON_MATCHES",
        }

    def profile(self, team):
        resolved = self.resolve_team(team)
        prof = engine.profile(self.rows, resolved, self.cutoff, self.mode == "historical", self.last)
        if self.mode == "current" and self.season:
            season_start = self.season[:4] + ("-01-01" if len(self.season) == 4 else "-07-01")
            team_current = sum(
                1 for r in self.rows
                if r.get("regulation") is not None
                and r["date"] >= season_start
                and team_key(resolved) in (team_key(r["home_team"]), team_key(r["away_team"]))
            )
            prof["current_season_matches"] = team_current
            prof["current_season_status"] = "AVAILABLE" if team_current > 0 else "STALE_NO_CURRENT_SEASON_MATCHES"
            if team_current == 0:
                prof["status"] = "INSUFFICIENT_DATA"
        if self.mode == "current":
            descriptive = engine.cc0_descriptive_profile(self.rows, resolved, self.cutoff, self.last)
            if descriptive is not None:
                prof["cc0_descriptive"] = descriptive
        return prof


def _load_multi_season(league: str, season: str) -> list:
    history = list(load(league, season))
    for earlier in available_seasons(league):
        if earlier >= season:
            break
        try:
            history.extend(load(league, earlier))
        except HTTPException as exc:
            if exc.status_code != 503:
                raise
    return deduplicate(history)


def analysis_scope(league: str, season: str, last: int = 5, before: date | None = None,
                   mode: Literal["current", "historical"] | None = None):
    if last not in engine.WINDOWS:
        raise HTTPException(422, detail="UNSUPPORTED_FORM_WINDOW")
    mode = mode or ("historical" if before is not None else "current")
    legacy_scope = league in LEAGUES and season in SEASONS
    if not legacy_scope and (mode != "current" or not getattr(get_settings(), "v6_cc0_reader_enabled", False)):
        raise HTTPException(422, detail="UNSUPPORTED_ARCHIVE_SCOPE")
    if legacy_scope and (blocked := source_block(league, season)):
        raise HTTPException(422, detail=blocked)
    try:
        cutoff = engine.evidence_cutoff(mode, before, datetime.now(ISTANBUL))
    except ValueError as exc:
        raise HTTPException(422, detail=str(exc)) from exc
    history = _load_multi_season(league, season) if legacy_scope else load(league, season, staged_scope=True)
    return Scope(history, mode, cutoff, last, league, season)


@router.get("/team-form")
def team_form(team: Team, scope: Annotated[Scope, Depends(analysis_scope)]):
    profile = scope.profile(team)
    return {**scope.metadata(), **{key: value for key, value in profile.items() if key != "goal_trends"}}


@router.get("/goal-trends")
def goal_trends(team: Team, scope: Annotated[Scope, Depends(analysis_scope)]):
    profile = scope.profile(team)
    result = {**scope.metadata(), **{key: profile[key] for key in ("team", "status", "coverage", "goal_trends")}}
    if "cc0_descriptive" in profile:
        result["cc0_descriptive"] = {
            key: profile["cc0_descriptive"][key]
            for key in ("source", "source_reported_matches", "publishable_prediction", "goal_trends")
        }
    return result


@router.get("/match-comparison")
def match_comparison(home_team: Team, away_team: Team, scope: Annotated[Scope, Depends(analysis_scope)],
                     include_technical: bool = False):
    if team_key(home_team) == team_key(away_team):
        raise HTTPException(422, detail="INVALID_COMPARISON_SCOPE")
    home, away = scope.resolve_team(home_team), scope.resolve_team(away_team)
    setting = get_settings().analysis_v2_weights
    try:
        weights = json.loads(setting) if setting is not None else engine.DEFAULT_WEIGHTS
        if not isinstance(weights, dict):
            raise ValueError("INVALID_ANALYSIS_WEIGHTS")
        result = engine.compare(scope.rows, home, away, scope.cutoff, scope.mode == "historical",
                                scope.last, weights=weights)
        if scope.mode == "current" and scope.season:
            season_start = scope.season[:4] + ("-01-01" if len(scope.season) == 4 else "-07-01")
            for t_prof in result.get("teams", []):
                descriptive = engine.cc0_descriptive_profile(scope.rows, t_prof["team"], scope.cutoff, scope.last)
                if descriptive is not None:
                    t_prof["cc0_descriptive"] = descriptive
                t_key = team_key(t_prof["team"])
                team_current = sum(
                    1 for r in scope.rows
                    if r.get("regulation") is not None
                    and r["date"] >= season_start
                    and t_key in (team_key(r["home_team"]), team_key(r["away_team"]))
                )
                t_prof["current_season_matches"] = team_current
                t_prof["current_season_status"] = "AVAILABLE" if team_current > 0 else "STALE_NO_CURRENT_SEASON_MATCHES"
            if any(t.get("current_season_matches", 0) == 0 for t in result.get("teams", [])):
                result["status"] = "INSUFFICIENT_DATA"
                result["assessment"] = None
                result["reason"] = "STALE_NO_CURRENT_SEASON_MATCHES"
    except ValueError as exc:
        raise HTTPException(503, detail="ANALYSIS_CONFIGURATION_UNAVAILABLE") from exc
    if include_technical and scope.league in LEAGUES and scope.season in SEASONS:
        def technical_history():
            _, *earlier = technical_seasons(scope.league, scope.season)
            return [*scope.rows, *load(scope.league, earlier[0])] if earlier else scope.rows

        attach_team_metrics(result["teams"], scope.league, scope.season, scope.cutoff,
                            history=scope.rows, load_history=technical_history)
    return {**scope.metadata(), **result}
