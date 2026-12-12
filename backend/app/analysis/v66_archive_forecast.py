"""Archive-backed experimental forecasts, never certified publications.

Use only manifest-verified history and the exact immutable bulletin snapshot.
No SQL, network, odds, AI calls or production writes.
"""
from collections import defaultdict, deque
from datetime import date
from hashlib import sha256
from itertools import groupby
from pathlib import Path
import json

from app.analysis import local_model_selection as selection
from app.analysis import local_rating as rating
from app.archive.team_identity import resolve_verified_team_id
from app.jobs.european_league_r2 import source_block
from app.storage.r2_daily import canonical, instant, prepare
from app.storage.r2_prediction_ledger import require_hash, validate_probabilities

VERSION = "V66_ARCHIVE_ELO_POISSON_NB_V1"


def model_hash():
    files = [Path(__file__), Path(selection.__file__), Path(rating.__file__)]
    return sha256(canonical({"version": VERSION, "files": [
        sha256(path.read_bytes()).hexdigest() for path in files]})).hexdigest()


def form_windows(history):
    result = {}
    for size in (5, 10, 20):
        rows = list(history)[-size:]
        result[str(size)] = {
            "played": len(rows), "wins": sum(g > c for _, g, c, *_ in rows),
            "draws": sum(g == c for _, g, c, *_ in rows),
            "losses": sum(g < c for _, g, c, *_ in rows),
            "goals_for": sum(r[1] for r in rows), "goals_against": sum(r[2] for r in rows)}
    return result


def build_forecast(fixture, rows, archive_sha, bulletin, *, now):
    """Return None for unavailable identity or insufficient past evidence."""
    require_hash(archive_sha)
    if now.utcoffset() is None:
        raise ValueError("FORECAST_CLOCK_REQUIRED")
    observed = instant(bulletin["observed_at"])
    day = date.fromisoformat(fixture["date"])
    if observed > now or bulletin["day"] != day.isoformat():
        raise ValueError("FORECAST_BULLETIN_TIME")
    # The bulletin must be the exact canonical snapshot schema, not an arbitrary report.
    if canonical(prepare(day, bulletin, observed)) != canonical(bulletin):
        raise ValueError("FORECAST_BULLETIN_SCHEMA")
    matches = [r for r in bulletin["matches"] if r["id"] == fixture["id"]]
    if len(matches) != 1:
        return None
    selected = matches[0]
    for field in ("id", "league_id", "season", "home_team", "away_team", "date",
                  "kickoff_time", "source_observed_at", "status", "score"):
        if selected.get(field) != fixture.get(field):
            raise ValueError("FORECAST_FIXTURE_CONFLICT")
    if (not selected.get("kickoff_time") or instant(selected["kickoff_time"]) <= now
            or selected.get("score") is not None
            or selected["status"] not in {"SCHEDULED", "NOT_STARTED", "TIMED", "UPCOMING", "NS"}
            or source_block(selected["league_id"], selected["season"])):
        return None
    league = selected["league_id"]
    # Only earlier Istanbul dates and evidence actually observed before capture.
    history_rows = [r for r in rows if r["league"] == league and r["date"] < day.isoformat()
                    and r["status"] == "FINISHED" and r["regulation"] is not None
                    and r["observed_at"] is not None and r["observed_at"] <= now
                    and r["kickoff_utc"] < r["observed_at"]
                    and not source_block(league, r["season"])]
    identities = []
    for side in ("home", "away"):
        name = selected[side + "_team"]
        ids = {str(r[pos + "_provider_team_id"]) for r in history_rows for pos in ("home", "away")
               if r[pos + "_provider_team_id"] is not None and r[pos + "_team"].casefold() == name.casefold()}
        verified = resolve_verified_team_id(league, name)
        if verified is not None:
            ids.add(str(verified))
        native = selected.get(side + "_provider_team_id")
        if native is not None:
            if selected["source"] != "bzzoiro" or ids - {str(native)}:
                return None
            ids.add(str(native))
        if len(ids) != 1:
            return None
        identities.append((league, "bzzoiro", ids.pop()))
    h, a = identities
    if h == a:
        return None
    replay = rating.Replay()
    history = defaultdict(lambda: deque(maxlen=20))
    tech = defaultdict(lambda: deque(maxlen=20))
    used = []
    latest = observed
    seen = set()
    ordered = sorted(history_rows, key=lambda r: (r["date"], str(r["provider_match_id"])))
    for stamp, batch in groupby(ordered, key=lambda r: r["date"]):
        d = date.fromisoformat(stamp)
        adapted = []
        for row in batch:
            mid = str(row["provider_match_id"])
            if mid in seen:
                raise ValueError("FORECAST_DUPLICATE_HISTORY")
            seen.add(mid)
            x, y = row["regulation"]
            if any(type(v) is not int or v < 0 for v in (x, y)):
                raise ValueError("FORECAST_SCORE_INVALID")
            home, away = [(league, "bzzoiro", str(row[s+"_provider_team_id"])) for s in ("home", "away")]
            if home == away:
                raise ValueError("FORECAST_TEAM_CONFLICT")
            for team, opp, g, c, venue in ((home, away, x, y, True), (away, home, y, x, False)):
                history[team].append((d, g, c, venue, replay.rating[opp]))
            adapted.append({"league": league, "home_identity": json.dumps(home[1:]),
                            "away_identity": json.dumps(away[1:]), "home_score": x, "away_score": y,
                            "home_team": row["home_team"], "away_team": row["away_team"]})
            latest = max(latest, row["observed_at"])
            values = {}
            technical_at = row.get("technical_observed_at")
            if technical_at is not None and row["kickoff_utc"] < technical_at <= now:
                for field in selection.MARKETS:
                    value = row.get(field)
                    if value is not None:
                        if len(value) != 2 or any(type(v) is not int or v < 0 for v in value):
                            raise ValueError("FORECAST_TECHNICAL_INVALID")
                        values[field] = list(value)
                        for team in (home, away):
                            tech[team, field].append((d, sum(value)))
                if values:
                    latest = max(latest, technical_at)
            used.append({"id": mid, "date": stamp, "home": home, "away": away, "score": [x,y],
                         "observed_at": row["observed_at"].isoformat(), "technical": values,
                         "technical_observed_at": technical_at.isoformat() if values else None})
        replay.apply_day(adapted)
    params = selection.lambdas(history, replay.rating, h, a, day)
    if params is None:
        return None
    # Fixed experimental model, not selected using target results.
    goals = selection.distribution(*params["ELO_POISSON"])
    output = {"1X2": goals["1X2"]}
    for market in ("OVER_2_5", "BTTS"):
        p = max(0., min(1., goals[market]))
        output[market] = [1-p, p]
    for field, line in selection.MARKETS.items():
        candidates = selection.technical_candidates(tech[h, field], tech[a, field], line, day)
        if candidates:
            p = candidates["NEG_BINOM_RECENCY"]
            output[field.upper()+"_OVER_"+str(line)+".5"] = [1-p, p]
    validate_probabilities(output)
    return {"model": VERSION, "archive_sha256": archive_sha,
            "bulletin_sha256": sha256(canonical(bulletin)).hexdigest(),
            "model_sha256": model_hash(), "evidence_observed_at": latest.isoformat(),
            "history_sha256": sha256(canonical(used)).hexdigest(),
            "history_matches": len(used), "team_samples": [len(history[h]), len(history[a])],
            "teams": [{"id": t[2], "elo": replay.rating[t], "form": form_windows(history[t])}
                      for t in (h, a)],
            "output": output, "publishable": False,
            "evidence": "MANIFEST_INTEGRITY_SOURCE_REPORTED_EXPERIMENTAL"}
