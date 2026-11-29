"""Explainable, point-in-time analysis of integrity-checked R2 season snapshots.

Read-only. Computes team profiles and head-to-head comparisons using only
verified R2 archive rows. No SQL, no odds, no fabricated data.
"""
from __future__ import annotations

from collections import Counter
from datetime import date, datetime, time
import unicodedata
from zoneinfo import ZoneInfo

from app.api.bundesliga_r2_archive import read_bundesliga_season
from app.api.es_en_r2_archive import read_season as read_es_en_season
from app.api.tr_r2_archive import read_turkish_season

LEAGUES = ("de.bl1", "en.pl", "es.1", "tr.1", "fr.1", "it.1", "be.1")
SEASONS = ("2024-2025", "2025-2026", "2026-2027")
TR_SEASONS = ("2024-2025", "2025-2026")
ISTANBUL = ZoneInfo("Europe/Istanbul")
MIN_MATCHES = 5
RULE_VERSION = "form-points-v1"
EDGE_THRESHOLD = 0.6


def available_seasons(league: str) -> tuple[str, ...]:
    return TR_SEASONS if league == "tr.1" else SEASONS


def team_key(name: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", name).casefold().split())


class SnapshotEvidence:
    """Wrap R2 store to track last_modified per object for observed_at proof.

    Every head_object() call records the object's last_modified timestamp.
    available_at() returns the latest modification time across all accessed
    objects, proving when the archive evidence was last verified.
    """

    def __init__(self, store):
        self.store = store
        self._last_modified: dict[str, datetime] = {}

    def list_objects(self, prefix=""):
        return self.store.list_objects(prefix)

    def head_object(self, key):
        info = self.store.head_object(key)
        if info is not None and isinstance(info.last_modified, datetime):
            self._last_modified[key] = info.last_modified
        return info

    def get_object(self, key):
        return self.store.get_object(key)

    def available_at(self) -> datetime | None:
        times = [
            ts for ts in self._last_modified.values()
            if isinstance(ts, datetime) and ts.utcoffset() is not None
        ]
        if not times:
            return None
        return max(times)


def _get_reader(league: str):
    if league == "de.bl1":
        import app.api.bundesliga_r2_archive as api
        return api.read_bundesliga_season
    if league in ("es.1", "en.pl"):
        import app.api.es_en_r2_archive as api
        return api.read_season
    if league == "tr.1":
        import app.api.tr_r2_archive as api
        return api.read_turkish_season
    if league in ("fr.1", "it.1", "be.1"):
        def _empty_reader(store, league, season):
            return []  # No verified R2 archive for these leagues
        return _empty_reader
    raise ValueError(f"UNSUPPORTED_LEAGUE:{league}")


def read_snapshot(store, league: str, season: str) -> list[dict]:
    """Read and deduplicate a verified R2 season snapshot.

    Wraps the store with SnapshotEvidence to capture last_modified timestamps
    for each accessed object. Each row is annotated with observed_at (the
    latest object modification time), enabling point-in-time analysis that
    prevents lookahead bias.
    """
    reader = _get_reader(league)
    proof = SnapshotEvidence(store)
    rows = reader(proof, league, season)
    available = proof.available_at()
    return deduplicate([{**row, "observed_at": available} for row in rows])


def deduplicate(rows: list[dict]) -> list[dict]:
    """Deduplicate by (date, home, away) identity; reject score conflicts."""
    identities = {}
    games = {}
    for row in rows:
        day = date.fromisoformat(row["date"])
        key = (day, team_key(row["home_team"]), team_key(row["away_team"]))
        score = row.get("regulation")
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


def cutoff_at(day: date) -> datetime:
    """Date-only fixtures do not prove a kickoff time. Exclude the entire local day."""
    return datetime.combine(day, time.min, tzinfo=ISTANBUL)


def team_games(rows: list[dict], team: str) -> list[dict]:
    key = team_key(team)
    return [row for row in rows if key in (team_key(row["home_team"]), team_key(row["away_team"]))]


def stats(scores: list[tuple[int, int]]) -> dict:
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


def team_profile(rows: list[dict], team: str, cutoff: datetime) -> dict:
    played = team_games(rows, team)
    valid = [row for row in played if row.get("regulation") is not None]
    eligible = [row for row in valid
                if row.get("observed_at") is not None
                and row["observed_at"] < cutoff]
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


def compare(rows: list[dict], home: str, away: str, day: date,
            *, reference_before: date | None = None, as_of: datetime | None = None) -> dict:
    """Compare two teams before a fixture day. Point-in-time: only matches
    whose observed_at is before the cutoff are considered.

    Returns status INSUFFICIENT_DATA when either team has fewer than
    MIN_MATCHES verified scored matches before cutoff.
    """
    cutoff = cutoff_at(day)
    evidence_cutoff = min(cutoff, cutoff_at(reference_before)) if reference_before else cutoff
    if as_of is not None:
        evidence_cutoff = min(evidence_cutoff, as_of)

    prior = [row for row in rows
             if date.fromisoformat(row["date"]) < evidence_cutoff.date()]

    profiles = [team_profile(prior, team, evidence_cutoff) for team in (home, away)]
    evidence_times = sorted({row["observed_at"].isoformat() for row in prior
                             if row.get("observed_at") is not None
                             and row["observed_at"] < evidence_cutoff})

    response = {
        "rule_version": RULE_VERSION,
        "cutoff": cutoff.isoformat(),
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
    edge = ("HOME_EDGE" if gap >= EDGE_THRESHOLD
            else "AWAY_EDGE" if gap <= -EDGE_THRESHOLD
            else "NO_EDGE")
    return {**response, "status": "AVAILABLE", "teams": profiles,
            "expected": edge, "points_gap": gap, "edge_threshold": EDGE_THRESHOLD}


def evaluate(target_rows: list[dict], reference_rows: list[dict],
             *, limit: int = 24) -> dict:
    """Holdout evaluation: whole-day chronological split.

    The latest 20% of target rows form the holdout. Reference rows with
    holdout IDs are reserved (not used as evidence) to prevent leakage.
    Returns INSUFFICIENT_DATA when no scored holdout matches are available.
    """
    if not target_rows:
        return {"status": "INSUFFICIENT_DATA", "scenarios": [],
                "excluded": 0, "holdout_start": None}

    boundary = date.fromisoformat(target_rows[len(target_rows) * 4 // 5]["date"])
    holdout = [row for row in target_rows
               if date.fromisoformat(row["date"]) >= boundary]
    candidates = [row for row in holdout if row.get("regulation") is not None]
    reserved = {row["id"] for row in holdout}
    reference = [row for row in reference_rows if row["id"] not in reserved]

    records = []
    excluded = 0
    for row in candidates:
        day = date.fromisoformat(row["date"])
        result = compare(reference, row["home_team"], row["away_team"], day,
                         reference_before=boundary)
        if result["status"] != "AVAILABLE":
            excluded += 1
            continue
        gf, ga = row["regulation"]
        actual = ("HOME_WIN" if gf > ga else "AWAY_WIN" if ga > gf else "DRAW")
        expected = result["expected"]
        aligned = {"HOME_EDGE": "HOME_WIN", "AWAY_EDGE": "AWAY_WIN"}
        outcome = ("ABSTAINED" if expected == "NO_EDGE"
                   else "ALIGNED" if aligned[expected] == actual
                   else "DIVERGED")
        records.append({
            "id": row["id"], "date": row["date"],
            "home": row["home_team"], "away": row["away_team"],
            "expected": expected, "actual": actual, "score": [gf, ga],
            "test_result": outcome,
            "sample": [p["last5"]["matches"] for p in result["teams"]],
            "coverage": result["coverage"], "source": result["source"],
            "points_gap": result["points_gap"],
            "evidence_timestamps": result["evidence_timestamps"],
            "observation": ("FORM_EDGE_DID_NOT_MATCH_RESULT" if outcome == "DIVERGED"
                            else "FORM_GAP_BELOW_THRESHOLD" if outcome == "ABSTAINED"
                            else "FORM_EDGE_MATCHED_RESULT"),
        })

    return {
        "status": "AVAILABLE" if records else "INSUFFICIENT_DATA",
        "rule_version": RULE_VERSION,
        "holdout_start": boundary.isoformat(),
        "excluded": excluded,
        "summary": dict(Counter(r["test_result"] for r in records)),
        "scenarios": records[-limit:][::-1],
        "scored_targets": len(candidates),
        "unscored_targets_excluded": len(holdout) - len(candidates),
        "ml_training": False,
        "ml_note": "Makine öğrenimi eğitimi yapılmamıştır; kural tabanlı karşılaştırma.",
    }
