"""Read-only current cup preview. No independently verified final, technical or AI claims."""
from datetime import datetime
from threading import Lock
from time import monotonic

from fastapi import HTTPException
from app.analysis import advanced_match_analysis as descriptive
from app.analysis.r2_match_analysis import ISTANBUL, team_key
from app.analysis.verified_read_cache import VerifiedReadCache
from app.providers.european_cups import EUROPEAN_CUPS
from app.providers.openligadb import OpenLigaDBProvider, LICENCE, LICENCE_URL

CUP_IDS = {item["league_id"]: item for item in EUROPEAN_CUPS.values()}
_CACHE = VerifiedReadCache(ttl_seconds=60, max_entries=3)
_LOCK = Lock()
_LAST_ATTEMPT = {}


def season_rows(league):
    entry = CUP_IDS[league]
    def load():
        with _LOCK:
            now = monotonic()
            if league in _LAST_ATTEMPT and now - _LAST_ATTEMPT[league] < 60:
                raise ValueError("SOURCE_COOLDOWN")
            _LAST_ATTEMPT[league] = now
        with OpenLigaDBProvider(timeout_seconds=4, max_retries=1) as provider:
            rows = provider.get_cup_season(entry["shortcut"])
        observed = datetime.now(ISTANBUL)
        ids = [row["provider_match_id"] for row in rows]
        if len(ids) != len(set(ids)) or any(not str(i).isdecimal() for i in ids):
            raise ValueError("CUP_ID_CONFLICT")
        return observed, rows
    try:
        return _CACHE.get(("openligadb", league, "2026-2027"), load, deadline=monotonic()+8)
    except Exception as exc:
        raise HTTPException(503, detail="CUP_SOURCE_UNAVAILABLE") from exc


def cup_analysis(selection, now):
    league, season, day, home, away, match_id = selection
    prefix = "fixture:openligadb:"
    if not match_id or not match_id.startswith(prefix) or not match_id[len(prefix):].isdecimal():
        raise HTTPException(422, detail="INVALID_COMPARISON_SCOPE")
    observed, rows = season_rows(league)
    candidates = [r for r in rows if r["provider_match_id"] == match_id[len(prefix):]
                  and r["league_id"] == league and r["season"] == season
                  and r["match_date"] == day and team_key(r["home_team"]) == home
                  and team_key(r["away_team"]) == away]
    if len(candidates) != 1:
        raise HTTPException(404, detail="VERIFIED_FIXTURE_NOT_FOUND")
    target = candidates[0]
    kickoff = target["start_time"]
    # Current preview only: a fresh observation cannot prove past availability.
    cutoff = min(datetime.now(ISTANBUL), kickoff.astimezone(ISTANBUL))
    eligible = []
    if observed < kickoff:
        for row in rows:
            if (row["league_id"] != league or row["season"] != season or
                    row["match_date"] >= day or row["start_time"] >= cutoff or
                    row["status"] != "FINISHED" or row["score"] is None):
                continue
            eligible.append({"id": row["provider_match_id"], "date": row["match_date"].isoformat(),
                "home_team": row["home_team"], "away_team": row["away_team"],
                "regulation": row["score"], "observed_at": observed,
                "source_url": "https://api.openligadb.de/getmatchdata/" + CUP_IDS[league]["shortcut"] + "/2026"})
    report = descriptive.compare(eligible, target["home_team"], target["away_team"], cutoff, False, 10)
    # Do not imply regulation-time evidence or a calibrated prediction.
    report["assessment"] = None
    return {**report, "league": league, "season": season, "cutoff": cutoff.isoformat(),
            "mode": "current", "model_version": "cup-source-preview-v1",
            "analysis_delivery": "COMPUTED", "generated_at": datetime.now(ISTANBUL).isoformat(),
            "match": {"id": match_id, "date": day.isoformat(), "home_team": target["home_team"],
                      "away_team": target["away_team"], "kickoff_time": kickoff.isoformat()},
            "source_evidence": {"archive": "SOURCE_REPORTED_NOT_R2", "licence": LICENCE,
                                "licence_url": LICENCE_URL, "observed_at": observed.isoformat()},
            "limitations": ["SINGLE_CUP_SEASON", "SOURCE_REPORTED_SCORES", "REGULATION_NOT_VERIFIED",
                            "TECHNICAL_ARCHIVE_UNAVAILABLE", "AI_ARCHIVE_UNAVAILABLE"],
            "ai_commentary": None}
