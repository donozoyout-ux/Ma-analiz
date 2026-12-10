"""Descriptive and point-in-time statistics from verified regulation scores."""
from math import isclose, isfinite

from app.analysis.r2_match_analysis import FORM_WINDOWS, cutoff_at, form_window, stats, team_games, team_key
from app.archive.team_identity import resolve_verified_team_id
from app.archive.bzzoiro_reader import ALLOWED_LICENCES
from app.jobs.v511_inventory import pair

WINDOWS = FORM_WINDOWS
MINIMUM = 5
DEFAULT_WEIGHTS = {"form": .30, "venue": .30, "attack": .20, "defense": .20}
EDGE_THRESHOLD = 5


def _pair_metric(values: list[int], total_matches: int) -> dict:
    """Summarize a numeric metric while keeping missing (None) distinct from real 0."""
    count = len(values)
    missing = total_matches - count
    if not count:
        return {
            "status": "NOT_AVAILABLE",
            "sample_size": 0,
            "missing": missing,
            "total": None,
            "average": None,
        }
    total = sum(values)
    return {
        "status": "AVAILABLE",
        "sample_size": count,
        "missing": missing,
        "total": total,
        "average": round(total / count, 2),
    }


def _technical_allowed(row: dict, cutoff, historical: bool) -> bool:
    if not historical or cutoff is None:
        return True
    tech_stamp = row.get("technical_observed_at") or row.get("observed_at")
    return tech_stamp is not None and tech_stamp < cutoff


def technical_from_rows(rows: list[dict], team: str, *, cutoff=None, historical: bool = False) -> dict:
    """Compute corner, first-half corner, yellow/red card, and referee coverage."""
    total_matches = len(rows)
    corners_for: list[int] = []
    corners_against: list[int] = []
    fh_corners_for: list[int] = []
    fh_corners_against: list[int] = []
    yellow_cards: list[int] = []
    red_cards: list[int] = []
    referees: set[str] = set()
    referee_matches = 0

    for row in rows:
        if not _technical_allowed(row, cutoff, historical):
            continue
        home = is_home(row, team)
        if row.get("corners") is not None:
            own, opp = row["corners"] if home else row["corners"][::-1]
            corners_for.append(own)
            corners_against.append(opp)
        if row.get("first_half_corners") is not None:
            own, opp = row["first_half_corners"] if home else row["first_half_corners"][::-1]
            fh_corners_for.append(own)
            fh_corners_against.append(opp)
        if row.get("yellow_cards") is not None:
            own = row["yellow_cards"][0] if home else row["yellow_cards"][1]
            yellow_cards.append(own)
        if row.get("red_cards") is not None:
            own = row["red_cards"][0] if home else row["red_cards"][1]
            red_cards.append(own)
        ref = row.get("referee") or row.get("referee_id")
        if ref is not None and str(ref).strip():
            referee_matches += 1
            referees.add(str(ref))

    return {
        "matches": total_matches,
        "corners_for": _pair_metric(corners_for, total_matches),
        "corners_against": _pair_metric(corners_against, total_matches),
        "first_half_corners_for": _pair_metric(fh_corners_for, total_matches),
        "first_half_corners_against": _pair_metric(fh_corners_against, total_matches),
        "yellow_cards": _pair_metric(yellow_cards, total_matches),
        "red_cards": _pair_metric(red_cards, total_matches),
        "referee": {
            "status": "AVAILABLE" if referee_matches else "NOT_AVAILABLE",
            "sample_size": referee_matches,
            "missing": total_matches - referee_matches,
            "distinct_referees": len(referees),
        },
    }


def select_games(rows, team, cutoff, historical):
    prior = sorted(
        (row for row in team_games(rows, team) if row["date"] < cutoff.date().isoformat()),
        key=lambda row: (row["date"], row["id"]), reverse=True,
    )
    scored = [row for row in prior if row["regulation"] is not None]
    eligible = [
        row for row in scored
        if (row["observed_at"] is not None and row["observed_at"] < cutoff)
        or (not historical and row["observed_at"] is None)
    ]
    return scored, eligible, {"unscored": len(prior) - len(scored),
                              "unproven": len(scored) - len(eligible)}


def status_for(candidate_count, eligible_count, required, historical):
    if eligible_count >= required:
        return "AVAILABLE"
    if historical and candidate_count >= required:
        return "INSUFFICIENT_TEMPORAL_EVIDENCE"
    return "INSUFFICIENT_DATA"


def is_home(row, team):
    if team_key(row["home_team"]) == team_key(team):
        return True
    lg = row.get("league")
    target_pid = resolve_verified_team_id(lg, team)
    if target_pid is not None:
        return resolve_verified_team_id(lg, row["home_team"], row.get("home_provider_team_id")) == target_pid
    return False


def oriented(row, team, field="regulation"):
    score = row[field]
    return score if is_home(row, team) else score[::-1]


def sample(rows):
    stamps = [row["observed_at"] for row in rows if row["observed_at"] is not None]
    return {
        "matches": len(rows),
        "first_date": rows[-1]["date"] if rows else None,
        "last_date": rows[0]["date"] if rows else None,
        "latest_observation": max(stamps).isoformat() if stamps else None,
        "source_urls": sorted({row["source_url"] for row in rows if row.get("source_url")}),
    }


def form(rows, team):
    scores = [oriented(row, team) for row in rows]
    result = {**stats(scores), **sample(rows)}
    count = len(scores)
    if count:
        result.update(
            goal_difference=sum(gf - ga for gf, ga in scores),
            total_goals_per_match=round(sum(gf + ga for gf, ga in scores) / count, 2),
            clean_sheet_rate=round(sum(ga == 0 for _, ga in scores) / count, 4),
            scoreless_rate=round(sum(gf == 0 for gf, _ in scores) / count, 4),
        )
    return result


def rate(hits, count):
    return {"hits": hits, "matches": count, "rate": round(hits / count, 4) if count else None}


def trends(rows, team):
    scores = [oriented(row, team) for row in rows]
    count = len(scores)
    total = {}
    for threshold in (.5, 1.5, 2.5, 3.5):
        over = sum(gf + ga > threshold for gf, ga in scores)
        total[str(threshold)] = {"over": rate(over, count), "under": rate(count - over, count)}
    both = sum(gf > 0 and ga > 0 for gf, ga in scores)
    halves = [row for row in rows if valid_half_time(row)]
    return {
        **sample(rows),
        "total_goals": total,
        "both_teams_score": {"yes": rate(both, count), "no": rate(count - both, count)},
        "team_goals_over": {
            str(threshold): rate(sum(gf > threshold for gf, _ in scores), count)
            for threshold in (.5, 1.5)
        },
        "half_time": ({"status": "AVAILABLE", **form(
            [{**row, "regulation": row["half_time"]} for row in halves], team
        )} if halves else {"status": "NOT_AVAILABLE", **sample([])}),
    }


def valid_half_time(row):
    score = row.get("half_time")
    return (isinstance(score, (list, tuple)) and len(score) == 2
            and all(type(value) is int and 0 <= value <= final
                    for value, final in zip(score, row["regulation"], strict=True)))


def profile(rows, team, cutoff, historical, last):
    scored, eligible, coverage = select_games(rows, team, cutoff, historical)
    window = eligible[:last]
    venues = {}
    venue_windows = {str(size): {} for size in WINDOWS}
    venue_tech = {}
    venue_tech_windows = {str(size): {} for size in WINDOWS}
    for venue in ("home", "away"):
        venue_rows = [row for row in eligible if is_home(row, team) == (venue == "home")]
        candidates = sum(is_home(row, team) == (venue == "home") for row in scored)
        venues[venue] = {**form(venue_rows[:5], team),
                         "status": status_for(candidates, len(venue_rows), MINIMUM, historical)}
        for size in WINDOWS:
            venue_windows[str(size)][venue] = form_window(venue_rows, size, lambda rows: form(rows, team))
            venue_tech_windows[str(size)][venue] = technical_from_rows(venue_rows[:size], team, cutoff=cutoff, historical=historical)
        venue_tech[venue] = venue_tech_windows[str(last)][venue]
    return {
        "team": team,
        "status": status_for(len(scored), len(eligible), MINIMUM, historical),
        "coverage": {**coverage, "eligible": len(eligible), "requested": last, "used": len(window)},
        "form": form(window, team),
        "windows": {str(size): form_window(eligible, size, lambda rows: form(rows, team))
                    for size in WINDOWS},
        "venue_windows": venue_windows,
        "technical_windows": {str(size): technical_from_rows(eligible[:size], team, cutoff=cutoff, historical=historical)
                              for size in WINDOWS},
        "technical_venue": venue_tech,
        "technical_venue_windows": venue_tech_windows,
        "goal_trends": trends(window, team),
        **venues,
    }



def cc0_descriptive_profile(rows, team, cutoff, last):
    matches = team_games(rows, team)
    observed, candidates = [], 0
    for row in matches:
        if row["date"] >= cutoff.date().isoformat():
            continue
        if row.get("archive_evidence") == "CC0_SOURCE_REPORTED":
            reported = pair(row.get("reported_score"))
            if reported is not None:
                observed.append({**row, "regulation": reported})
                candidates += 1
        elif row.get("regulation") is not None:
            technical_source = row.get("technical_source", "")
            if (row.get("technical_licence") in ALLOWED_LICENCES or row.get("source_licence") in ALLOWED_LICENCES
                    or "bzzoiro" in str(technical_source).lower()):
                # Provider-derived metrics stay separate from the CC0 view.
                row = {**row, **dict.fromkeys(("corners", "first_half_corners", "yellow_cards",
                                               "red_cards", "referee", "referee_id"))}
            observed.append(row)
    if candidates == 0:
        return None
    result = profile(observed, team, cutoff, False, last)
    return {"source": "CC0_SOURCE_REPORTED", "source_reported_matches": candidates,
            "publishable_prediction": False,
            **{key: result[key] for key in ("windows", "venue_windows", "technical_windows", "technical_venue_windows", "goal_trends")}}


def assessment(teams, weights):
    if (weights.keys() != DEFAULT_WEIGHTS.keys()
            or any(type(value) not in (int, float) or not isfinite(value) or value < 0
                   for value in weights.values())
            or not isclose(sum(weights.values()), 1)):
        raise ValueError("INVALID_ANALYSIS_WEIGHTS")
    values = []
    for team, venue in zip(teams, ("home", "away"), strict=True):
        recent = team["windows"]["5"]
        gf, ga = recent["goals_for"], recent["goals_against"]
        values.append({
            "form": 100 * recent["points_per_match"] / 3,
            "venue": 100 * team[venue]["points_per_match"] / 3,
            "attack": 100 * gf / (1 + gf),
            "defense": 100 / (1 + ga),
        })
    scores = [sum(parts[key] * weight for key, weight in weights.items()) for parts in values]
    gap = round(scores[0] - scores[1], 2)
    return {
        "weights": weights, "scores": [round(score, 2) for score in scores],
        "components": [{key: round(value, 2) for key, value in parts.items()} for parts in values],
        "stronger_indicators": [[key for key in weights if parts[key] > other[key]]
                                for parts, other in (values, values[::-1])],
        "gap": gap, "edge_threshold": EDGE_THRESHOLD,
        "advantage": ("HOME_EDGE" if gap >= EDGE_THRESHOLD else
                      "AWAY_EDGE" if gap <= -EDGE_THRESHOLD else "NET_AVANTAJ_YOK"),
    }


def compare(rows, home, away, cutoff, historical, last, *, weights=None):
    teams = [profile(rows, team, cutoff, historical, last) for team in (home, away)]
    statuses = [teams[0]["status"], teams[1]["status"],
                teams[0]["home"]["status"], teams[1]["away"]["status"]]
    if "INSUFFICIENT_DATA" in statuses:
        status = "INSUFFICIENT_DATA"
    elif "INSUFFICIENT_TEMPORAL_EVIDENCE" in statuses:
        status = "INSUFFICIENT_TEMPORAL_EVIDENCE"
    else:
        status = "AVAILABLE"
    return {
        "status": status, "teams": teams,
        "assessment": assessment(teams, DEFAULT_WEIGHTS if weights is None else weights)
        if status == "AVAILABLE" else None,
    }


def evidence_cutoff(mode, before, now):
    if mode == "historical":
        if before is None or before > now.date():
            raise ValueError("INVALID_HISTORICAL_CUTOFF")
        return cutoff_at(before)
    if before is not None:
        raise ValueError("CUTOFF_REQUIRES_HISTORICAL_MODE")
    return now
