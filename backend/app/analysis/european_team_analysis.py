"""Shared team analysis engine for European competitions (domestic + UEFA scopes).

Never labels domestic league matches as UEFA matches, and explicitly reports
``european_history_status = "NOT_AVAILABLE"`` when no UEFA history exists.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from app.analysis import advanced_match_analysis as engine
from app.analysis.archive_readback import canonical_team_alias
from app.analysis.r2_match_analysis import ISTANBUL, team_key

EUROPEAN_LEAGUE_IDS = frozenset({"uefa.cl", "uefa.el", "uefa.ecl"})
AnalysisScope = Literal["domestic", "european", "all"]


def row_competition_scope(row: dict[str, Any]) -> str:
    if row.get("competition_scope") == "european" or row.get("league") in EUROPEAN_LEAGUE_IDS:
        return "european"
    return "domestic"


def _collect_provider_ids(all_rows: list[dict[str, Any]], team: str) -> set[int]:
    exact = team_key(team)
    alias = canonical_team_alias(team)
    ids: set[int] = set()
    for row in all_rows:
        for name_f, id_f in (("home_team", "home_provider_team_id"), ("away_team", "away_provider_team_id")):
            name = row.get(name_f)
            pid = row.get(id_f)
            if not name or not isinstance(pid, int) or isinstance(pid, bool):
                continue
            if team_key(name) == exact or canonical_team_alias(name) == alias:
                ids.add(pid)
    return ids


def resolve_team_rows(
    all_rows: list[dict[str, Any]],
    team: str,
    *,
    scope: AnalysisScope = "all",
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Filter rows for ``team`` across domestic and/or European competitions."""
    if scope not in {"domestic", "european", "all"}:
        raise ValueError("INVALID_COMPETITION_SCOPE")

    exact = team_key(team)
    alias = canonical_team_alias(team)
    provider_ids = _collect_provider_ids(all_rows, team)

    matched_all: list[dict[str, Any]] = []
    canonical_name: str | None = None
    for row in all_rows:
        is_match = False
        for name_f, id_f in (("home_team", "home_provider_team_id"), ("away_team", "away_provider_team_id")):
            name = row.get(name_f) or ""
            pid = row.get(id_f)
            if (isinstance(pid, int) and not isinstance(pid, bool) and pid in provider_ids) or (
                team_key(name) == exact or canonical_team_alias(name) == alias
            ):
                is_match = True
                if canonical_name is None or team_key(name) == exact:
                    canonical_name = name
        if is_match:
            comp_scope = row_competition_scope(row)
            matched_all.append({**row, "competition_scope": comp_scope})

    domestic_count = sum(1 for r in matched_all if r["competition_scope"] == "domestic")
    european_count = sum(1 for r in matched_all if r["competition_scope"] == "european")

    if scope == "domestic":
        scoped = [r for r in matched_all if r["competition_scope"] == "domestic"]
    elif scope == "european":
        scoped = [r for r in matched_all if r["competition_scope"] == "european"]
    else:
        scoped = matched_all

    # Normalize the matched team's display name inside scoped rows so engine.profile matches uniformly
    resolved_name = canonical_name or team
    normalized_scoped: list[dict[str, Any]] = []
    for r in scoped:
        copy = dict(r)
        if (isinstance(r.get("home_provider_team_id"), int) and r.get("home_provider_team_id") in provider_ids) or (
            team_key(r["home_team"]) == exact or canonical_team_alias(r["home_team"]) == alias
        ):
            copy["home_team"] = resolved_name
        if (isinstance(r.get("away_provider_team_id"), int) and r.get("away_provider_team_id") in provider_ids) or (
            team_key(r["away_team"]) == exact or canonical_team_alias(r["away_team"]) == alias
        ):
            copy["away_team"] = resolved_name
        normalized_scoped.append(copy)

    meta = {
        "resolved_team": resolved_name,
        "provider_team_ids": sorted(provider_ids),
        "scope": scope,
        "domestic_matches": domestic_count,
        "european_matches": european_count,
        "european_history_status": "AVAILABLE" if european_count > 0 else "NOT_AVAILABLE",
        "leagues_used": sorted({r["league"] for r in normalized_scoped if r.get("league")}),
    }
    return normalized_scoped, meta


def analyze_european_team(
    all_rows: list[dict[str, Any]],
    team: str,
    *,
    scope: AnalysisScope = "all",
    cutoff: datetime | None = None,
    historical: bool = False,
    last: int = 5,
) -> dict[str, Any]:
    """Run multi-competition analysis for a team across domestic and/or European scopes."""
    if last not in engine.WINDOWS:
        raise ValueError("UNSUPPORTED_FORM_WINDOW")
    cutoff = cutoff or datetime.now(ISTANBUL)
    scoped_rows, meta = resolve_team_rows(all_rows, team, scope=scope)
    if not scoped_rows:
        return {
            **meta,
            "team": meta["resolved_team"],
            "status": "INSUFFICIENT_DATA",
            "coverage": {"unscored": 0, "unproven": 0, "eligible": 0, "requested": last, "used": 0},
            "windows": {str(size): {"matches": 0, "required_matches": size, "status": "INSUFFICIENT_DATA"}
                        for size in engine.WINDOWS},
            "technical_windows": {str(size): engine.technical_from_rows([], meta["resolved_team"])
                                  for size in engine.WINDOWS},
        }
    prof = engine.profile(scoped_rows, meta["resolved_team"], cutoff, historical, last)
    return {**meta, **prof}
