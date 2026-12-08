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
        return {"mode": self.mode, "cutoff": self.cutoff.isoformat(),
                "source": "VERIFIED_R2_SOURCE_REPORTED", "minimum_matches": engine.MINIMUM}

    def profile(self, team):
        return engine.profile(self.rows, self.resolve_team(team), self.cutoff,
                              self.mode == "historical", self.last)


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
    if league not in LEAGUES or season not in SEASONS:
        raise HTTPException(422, detail="UNSUPPORTED_ARCHIVE_SCOPE")
    if blocked := source_block(league, season):
        raise HTTPException(422, detail=blocked)
    mode = mode or ("historical" if before is not None else "current")
    try:
        cutoff = engine.evidence_cutoff(mode, before, datetime.now(ISTANBUL))
    except ValueError as exc:
        raise HTTPException(422, detail=str(exc)) from exc
    return Scope(_load_multi_season(league, season), mode, cutoff, last, league, season)


@router.get("/team-form")
def team_form(team: Team, scope: Annotated[Scope, Depends(analysis_scope)]):
    profile = scope.profile(team)
    return {**scope.metadata(), **{key: value for key, value in profile.items() if key != "goal_trends"}}


@router.get("/goal-trends")
def goal_trends(team: Team, scope: Annotated[Scope, Depends(analysis_scope)]):
    profile = scope.profile(team)
    return {**scope.metadata(), **{key: profile[key] for key in ("team", "status", "coverage", "goal_trends")}}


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
    except ValueError as exc:
        raise HTTPException(503, detail="ANALYSIS_CONFIGURATION_UNAVAILABLE") from exc
    if include_technical:
        def technical_history():
            _, *earlier = technical_seasons(scope.league, scope.season)
            return [*scope.rows, *load(scope.league, earlier[0])] if earlier else scope.rows

        attach_team_metrics(result["teams"], scope.league, scope.season, scope.cutoff,
                            history=scope.rows, load_history=technical_history)
    return {**scope.metadata(), **result}
