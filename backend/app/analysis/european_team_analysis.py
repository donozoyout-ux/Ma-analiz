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
    exact_ids: set[int] = set()
    alias_ids: set[int] = set()
    for row in all_rows:
        for name_f, id_f in (("home_team", "home_provider_team_id"), ("away_team", "away_provider_team_id")):
            name = row.get(name_f)
            pid = row.get(id_f)
            if not name or not isinstance(pid, int) or isinstance(pid, bool):
                continue
            if team_key(name) == exact:
                exact_ids.add(pid)
            elif canonical_team_alias(name) == alias:
                alias_ids.add(pid)
    # Prefer exact name match; fall back to alias only if it resolves to a single unambiguous provider ID.
    if exact_ids:
        return exact_ids
    return alias_ids


def _side_matches(name: str, pid: Any, exact: str, provider_ids: set[int]) -> bool:
    has_pid = isinstance(pid, int) and not isinstance(pid, bool)
    if provider_ids:
        if has_pid:
            return pid in provider_ids
        return team_key(name) == exact
    return team_key(name) == exact


def resolve_team_rows(
    all_rows: list[dict[str, Any]],
    team: str,
    *,
    scope: AnalysisScope = "all",
    team_id: int | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Filter rows for ``team`` across domestic and/or European competitions."""
    if scope not in {"domestic", "european", "all"}:
        raise ValueError("INVALID_COMPETITION_SCOPE")

    exact = team_key(team)
    provider_ids = {team_id} if isinstance(team_id, int) and not isinstance(team_id, bool) else _collect_provider_ids(all_rows, team)
    if len(provider_ids) > 1:
        return [], {
            "resolved_team": team,
            "provider_team_ids": sorted(provider_ids),
            "ambiguous_identity": True,
            "scope": scope,
            "domestic_matches": 0,
            "european_matches": 0,
            "european_history_status": "NOT_AVAILABLE",
            "leagues_used": [],
        }

    matched_all: list[dict[str, Any]] = []
    canonical_name: str | None = None
    for row in all_rows:
        is_match = False
        for name_f, id_f in (("home_team", "home_provider_team_id"), ("away_team", "away_provider_team_id")):
            name = row.get(name_f) or ""
            pid = row.get(id_f)
            if _side_matches(name, pid, exact, provider_ids):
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
        if _side_matches(r["home_team"], r.get("home_provider_team_id"), exact, provider_ids):
            copy["home_team"] = resolved_name
        if _side_matches(r["away_team"], r.get("away_provider_team_id"), exact, provider_ids):
            copy["away_team"] = resolved_name
        normalized_scoped.append(copy)

    meta = {
        "resolved_team": resolved_name,
        "provider_team_ids": sorted(provider_ids),
        "ambiguous_identity": False,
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
    team_id: int | None = None,
) -> dict[str, Any]:
    """Run multi-competition analysis for a team across domestic and/or European scopes."""
    if last not in engine.WINDOWS:
        raise ValueError("UNSUPPORTED_FORM_WINDOW")
    cutoff = cutoff or datetime.now(ISTANBUL)
    scoped_rows, meta = resolve_team_rows(all_rows, team, scope=scope, team_id=team_id)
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
