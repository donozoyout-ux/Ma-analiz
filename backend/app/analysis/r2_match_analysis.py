"""Explainable, point-in-time analysis of integrity-checked R2 season snapshots."""
from collections import Counter
from datetime import date, datetime, time
import unicodedata
from zoneinfo import ZoneInfo

from app.api.bundesliga_r2_archive import read_bundesliga_season
from app.api.es_en_r2_archive import read_season
from app.api.tr_r2_archive import read_turkish_season

LEAGUES = ("de.bl1", "en.pl", "es.1", "tr.1")
SEASONS = ("2024-2025", "2025-2026", "2026-2027")
ISTANBUL = ZoneInfo("Europe/Istanbul")
MIN_MATCHES = 5
RULE_VERSION = "form-points-v1"
EDGE_THRESHOLD = 0.6


def available_seasons(league):
    return SEASONS[:2] if league == "tr.1" else SEASONS


def team_key(name):
    return " ".join(unicodedata.normalize("NFKC", name).casefold().split())


class SnapshotEvidence:
    """Expose only reads and collect provenance for each object actually verified."""

    def __init__(self, store):
        self.store = store
        self.heads = {}

    def list_objects(self, prefix):
        return self.store.list_objects(prefix)

    def head_object(self, key):
        if key not in self.heads:
            self.heads[key] = self.store.head_object(key)
        return self.heads[key]

    def get_object(self, key):
        info = self.head_object(key)
        if info is None:
            raise ValueError("ARCHIVE_OBJECT_MISSING")
        body = self.store.get_object(key)
        if len(body) != info.size:
            raise ValueError("ARCHIVE_OBJECT_SIZE_CHANGED")
        return body

    def available_at(self):
        times = [info.last_modified for info in self.heads.values()]
        if not times or any(not isinstance(ts, datetime) or ts.utcoffset() is None for ts in times):
            return None
        return max(times)


def read_snapshot(store, league, season):
    proof = SnapshotEvidence(store)
    if league == "de.bl1":
        rows = read_bundesliga_season(proof, season)
    elif league == "tr.1":
        rows = read_turkish_season(proof, season)
    else:
        rows = read_season(proof, league, season)
    available = proof.available_at()
    return deduplicate([{**row, "observed_at": available} for row in rows])


def deduplicate(rows):
    identities = {}
    games = {}
    for row in rows:
        day = date.fromisoformat(row["date"])
        key = (day, team_key(row["home_team"]), team_key(row["away_team"]))
        score = row["regulation"]
        if score is not None:
            if (not isinstance(score, (list, tuple)) or len(score) != 2
                    or any(type(value) is not int or value < 0 for value in score)):
                raise ValueError("ARCHIVE_SCORE_INVALID")
            score = tuple(score)
        if identities.setdefault(row["id"], key) != key:
            raise ValueError("ARCHIVE_MATCH_ID_CONFLICT")
        previous = games.get(key)
        if previous is not None and previous["regulation"] != score:
            raise ValueError("ARCHIVE_MATCH_SCORE_CONFLICT")
        games.setdefault(key, {**row, "regulation": score})
    return sorted(games.values(), key=lambda row: (row["date"], row["id"]))


def cutoff_at(day):
    # Date-only fixtures do not prove a kickoff time. Exclude the entire local fixture day.
    return datetime.combine(day, time.min, tzinfo=ISTANBUL)


def team_games(rows, team):
    key = team_key(team)
    return [row for row in rows if key in (team_key(row["home_team"]), team_key(row["away_team"]))]


def stats(scores):
    count = len(scores)
    if not count:
        return {"matches": 0}
    wins = sum(gf > ga for gf, ga in scores)
    draws = sum(gf == ga for gf, ga in scores)
    return {
        "matches": count, "wins": wins, "draws": draws, "losses": count - wins - draws,
        "goals_for": round(sum(gf for gf, _ in scores) / count, 2),
        "goals_against": round(sum(ga for _, ga in scores) / count, 2),
        "win_rate": round(wins / count, 4), "draw_rate": round(draws / count, 4),
        "clean_sheets": sum(ga == 0 for _, ga in scores),
        "points_per_match": round((wins * 3 + draws) / count, 2),
        "form": ["W" if gf > ga else "D" if gf == ga else "L" for gf, ga in scores],
    }


def team_profile(rows, team, cutoff):
    played = team_games(rows, team)
    valid = [row for row in played if row["regulation"] is not None]
    eligible = [row for row in valid if row["observed_at"] is not None and row["observed_at"] < cutoff]
    home, away, overall = [], [], []
    for row in reversed(eligible):
        is_home = team_key(row["home_team"]) == team_key(team)
        score = row["regulation"] if is_home else row["regulation"][::-1]
        overall.append(score)
        (home if is_home else away).append(score)
    return {
        "team": team, "sample": len(eligible), "unscored": len(played) - len(valid),
        "not_available_at_cutoff": len(valid) - len(eligible),
        "last5": stats(overall[:5]), "last10": stats(overall[:10]),
        "home": stats(home), "away": stats(away),
    }


def compare(rows, home, away, day, *, reference_before=None, as_of=None):
    cutoff = cutoff_at(day)
    evidence_cutoff = min(cutoff, cutoff_at(reference_before)) if reference_before else cutoff
    if as_of is not None:
        evidence_cutoff = min(evidence_cutoff, as_of)
    prior = [row for row in rows if date.fromisoformat(row["date"]) < evidence_cutoff.date()]
    profiles = [team_profile(prior, team, evidence_cutoff) for team in (home, away)]
    evidence_times = sorted({row["observed_at"].isoformat() for row in prior
                             if row["observed_at"] is not None and row["observed_at"] < evidence_cutoff})
    response = {
        "rule_version": RULE_VERSION, "cutoff": cutoff.isoformat(),
        "reference_cutoff": evidence_cutoff.isoformat(),
        "evidence_timestamps": evidence_times,
        "source": "VERIFIED_R2_SOURCE_REPORTED",
        "minimum_matches": MIN_MATCHES,
        "coverage": [{key: p[key] for key in ("team", "sample", "unscored", "not_available_at_cutoff")}
                     for p in profiles],
    }
    if any(p["sample"] < MIN_MATCHES for p in profiles):
        return {**response, "status": "INSUFFICIENT_DATA",
                "reason": ("AVAILABILITY_UNPROVEN" if any(
                    p["sample"] < MIN_MATCHES <= p["sample"] + p["not_available_at_cutoff"]
                    for p in profiles) else "MINIMUM_MATCHES_NOT_MET")}

    home_profile, away_profile = profiles
    gap = round(home_profile["last5"]["points_per_match"] - away_profile["last5"]["points_per_match"], 2)
    edge = "HOME_EDGE" if gap >= EDGE_THRESHOLD else "AWAY_EDGE" if gap <= -EDGE_THRESHOLD else "NO_EDGE"
    return {**response, "status": "AVAILABLE", "teams": profiles,
            "expected": edge, "points_gap": gap, "edge_threshold": EDGE_THRESHOLD}


def evaluate(target_rows, reference_rows, *, limit=24):
    if not target_rows:
        return {"status": "INSUFFICIENT_DATA", "scenarios": [], "excluded": 0, "holdout_start": None}
    # Whole-day chronological split. The reference set is frozen before holdout.
    boundary = date.fromisoformat(target_rows[len(target_rows) * 4 // 5]["date"])
    holdout = [row for row in target_rows if date.fromisoformat(row["date"]) >= boundary]
    candidates = [row for row in holdout if row["regulation"] is not None]
    # Reserve all holdout IDs even if callers pass the target snapshot as evidence.
    reserved = {row["id"] for row in holdout}
    reference = [row for row in reference_rows if row["id"] not in reserved]
    records = []
    excluded = 0
    for row in candidates:
        day = date.fromisoformat(row["date"])
        result = compare(reference, row["home_team"], row["away_team"], day, reference_before=boundary)
        if result["status"] != "AVAILABLE":
            excluded += 1
            continue
        gf, ga = row["regulation"]
        actual = "HOME_WIN" if gf > ga else "AWAY_WIN" if ga > gf else "DRAW"
        expected = result["expected"]
        aligned = {"HOME_EDGE": "HOME_WIN", "AWAY_EDGE": "AWAY_WIN"}
        outcome = "ABSTAINED" if expected == "NO_EDGE" else "ALIGNED" if aligned[expected] == actual else "DIVERGED"
        records.append({
            "id": row["id"], "date": row["date"], "home": row["home_team"], "away": row["away_team"],
            "expected": expected, "actual": actual, "score": [gf, ga], "test_result": outcome,
            "sample": [p["last5"]["matches"] for p in result["teams"]],
            "coverage": result["coverage"], "source": result["source"],
            "points_gap": result["points_gap"], "evidence_timestamps": result["evidence_timestamps"],
            "observation": ("FORM_EDGE_DID_NOT_MATCH_RESULT" if outcome == "DIVERGED" else
                            "FORM_GAP_BELOW_THRESHOLD" if outcome == "ABSTAINED" else "FORM_EDGE_MATCHED_RESULT"),
        })
    return {
        "status": "AVAILABLE" if records else "INSUFFICIENT_DATA",
        "rule_version": RULE_VERSION, "holdout_start": boundary.isoformat(), "excluded": excluded,
        "summary": dict(Counter(r["test_result"] for r in records)),
        "scenarios": records[-limit:][::-1], "scored_targets": len(candidates),
        "unscored_targets_excluded": len(holdout) - len(candidates),
    }
