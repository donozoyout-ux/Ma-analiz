"""Exact provider identity resolution with explicit league event evidence."""
from datetime import date


def positive_id(value):
    return isinstance(value, (int, str)) and not isinstance(value, bool) and str(value).isascii() and str(value).isdecimal() and int(value) > 0


def event_league(raw):
    nested = raw.get("league")
    values = [v for v in (raw.get("league_id"), nested.get("id") if isinstance(nested, dict) else None) if v is not None]
    if not values or not all(positive_id(v) for v in values) or len({str(v) for v in values}) != 1:
        return None
    return str(values[0])


def event_side(raw, side):
    name = raw.get(side + "_team")
    pid = raw.get(side + "_team_id")
    if isinstance(name, dict):
        nested_id = name.get("id")
        if pid is not None and nested_id is not None and str(pid) != str(nested_id):
            return None, None
        pid = pid if pid is not None else nested_id
        name = name.get("name")
    return (str(pid), name.strip()) if positive_id(pid) and isinstance(name, str) and name.strip() else (None, None)


def resolve(provider, league_id, aliases, *, seasons=(), before=None, teams=None):
    league_id = str(league_id)
    aliases = {name.strip().casefold() for name in aliases}
    candidates = {}
    conflicts = set()
    teams = provider.list_teams(league_id=league_id) if teams is None else teams
    for row in teams:
        name, pid = row.get("name"), row.get("id")
        if not isinstance(name, str) or name.strip().casefold() not in aliases or not positive_id(pid):
            continue
        pid = str(pid)
        if row.get("league_id") is not None and str(row["league_id"]) != league_id:
            conflicts.add(pid)
            continue
        candidates[pid] = {"id": pid, "name": name, "league_id": league_id,
                           "evidence": "TEAM_CATALOG" if str(row.get("league_id")) == league_id else None}
    if len(candidates) == 1 and not conflicts and next(iter(candidates.values()))["evidence"]:
        return list(candidates.values())
    # A missing league_id is not inferred from request filters. Prove it using
    # explicit league and side identities in season event payloads.
    observed = {}
    for season in sorted(seasons, key=lambda x: str(x.get("start_date") or ""), reverse=True):
        if not positive_id(season.get("id")) or season.get("year") not in (2024, 2025, 2026):
            continue
        rows = provider.list_events_all(league_id=league_id, season_id=str(season["id"]),
                                        date_from=date(2024, 7, 1), date_to=before)
        for raw in rows:
            if not isinstance(raw, dict) or event_league(raw) != league_id:
                continue
            for side in ("home", "away"):
                pid, name = event_side(raw, side)
                if pid and name.casefold() in aliases:
                    observed[pid] = {"id": pid, "name": name, "league_id": league_id,
                                     "evidence": "LEAGUE_SEASON_EVENT"}
        if observed:
            break
    ids = set(candidates) | set(observed) | conflicts
    if len(ids) != 1 or conflicts:
        return []
    pid = next(iter(ids))
    return [observed[pid]] if pid in observed else []
