"""Bounded read-only team metrics from permitted, verified SQL observations."""
from collections import defaultdict
from contextlib import contextmanager
from hashlib import sha256

from fastapi import HTTPException
from sqlalchemy import func, or_, select

from app.analysis.r2_match_analysis import team_key
from app.api.match_center import ALIASES, read_db
from app.models import ActiveMatch, ActiveStatistic, MatchResult
from app.storage import lifecycle

METRICS = {"Corner Kicks": "corners_for", "Yellow Cards": "yellow_cards", "Red Cards": "red_cards"}
METRIC_NAMES = ("corners_for", "corners_against", "yellow_cards", "red_cards")
MAX_ROWS = 250


def team_metrics(session, league, season, teams, cutoff, *, archive_receipts=None):
    by_name = {team_key(team): team for team in teams}
    rows = session.execute(
        select(ActiveMatch, MatchResult, ActiveStatistic)
        .join(MatchResult, MatchResult.match_id == ActiveMatch.id)
        .join(ActiveStatistic, ActiveStatistic.match_id == ActiveMatch.id)
        .where(
            ActiveMatch.league_id.in_(ALIASES.get(league, (league,))),
            ActiveMatch.season == season,
            or_(func.lower(func.trim(ActiveMatch.home_team)).in_(by_name),
                func.lower(func.trim(ActiveMatch.away_team)).in_(by_name)),
            ActiveMatch.status == "FINISHED",
            ActiveMatch.start_time < cutoff,
            MatchResult.status == "FINAL",
            MatchResult.verified_at >= ActiveMatch.start_time,
            MatchResult.verified_at < cutoff,
            MatchResult.home_score >= 0,
            MatchResult.away_score >= 0,
            ActiveStatistic.name.in_(METRICS),
            ActiveStatistic.unit == "count",
            ActiveStatistic.verified_at < cutoff,
        )
        .limit(MAX_ROWS + 1)
    ).all()
    if len(rows) > MAX_ROWS:
        return {team: {"status": "NOT_VERIFIED"} for team in teams}

    observations = defaultdict(dict)
    sources = defaultdict(list)
    for match, result, stat in rows:
        sides = [by_name.get(team_key(match.home_team)), by_name.get(team_key(match.away_team))]
        if not any(sides) or not lifecycle.technical_valid(stat, result, cutoff, match):
            continue
        permission = lifecycle.policy_for(session, match, "statistics", stat)
        if not permission or (permission["licence"], permission["reference"]) != (stat.licence, stat.permission_reference):
            continue
        if archive_receipts is not None:
            grant = lifecycle.policy_for(session, match, "analysis_snapshots", stat)
            if grant != permission:
                continue
        fixture = (lifecycle.aware(match.start_time), team_key(match.home_team), team_key(match.away_team))
        stamp = lifecycle.aware(stat.observed_at)
        values = (stat.home_value, stat.away_value)
        key = (fixture, stat.name)
        revisions = observations[key]
        revisions.setdefault(stamp, set()).add(values)
        if archive_receipts is not None:
            sources[key, stamp].append({
                "provider": stat.provider, "provider_statistic_id": stat.provider_statistic_id,
                "source_url": stat.source_url, "licence": permission["licence"],
                "permission_reference": permission["reference"], "verified_at": lifecycle.aware(stat.verified_at).isoformat(),
                "sha256": sha256(lifecycle.json_bytes(lifecycle.sql_snapshot(stat))).hexdigest(),
            })

    samples = defaultdict(lambda: defaultdict(list))
    for (fixture, metric), revisions in observations.items():
        _, home, away = fixture
        latest = max(revisions)
        values = revisions[latest]
        if len(values) != 1:
            continue
        if archive_receipts is not None:
            archive_receipts.extend(sources[(fixture, metric), latest])
        home_value, away_value = next(iter(values))
        for key, own, opposing in ((home, home_value, away_value), (away, away_value, home_value)):
            if key in by_name:
                samples[by_name[key]][METRICS[metric]].append(own)
                if metric == "Corner Kicks":
                    samples[by_name[key]]["corners_against"].append(opposing)
    return {team: {"status": "AVAILABLE" if samples[team] else "NOT_AVAILABLE",
                   "metrics": {name: {"average": round(float(sum(values) / len(values)), 2),
                                      "matches": len(values)}
                               for name, values in samples[team].items()}}
            for team in teams}


def attach_team_metrics(profiles, league, season, cutoff, *, preserve_archived=False):
    names = [profile["team"] for profile in profiles]
    try:
        with contextmanager(read_db)() as session:
            metrics = team_metrics(session, league, season, names, cutoff)
    except HTTPException:
        metrics = {name: {"status": "NOT_VERIFIED"} for name in names}
    for profile in profiles:
        technical = metrics[profile["team"]]
        archived = profile.get("technical") if preserve_archived else None
        values = {**dict.fromkeys(METRIC_NAMES), **technical.get("metrics", {})}
        if archived and archived["status"] == "AVAILABLE":
            values.update({name: value for name, value in archived["metrics"].items() if value is not None})
            technical = archived
        profile["technical"] = {**technical, "metrics": values}
