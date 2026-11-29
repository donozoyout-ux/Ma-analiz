"""Read-only entry points for rule-based archive analysis and retrospective lessons.

Endpoints:
  GET /analysis/r2/teams?league=&season=  -> teams + fixtures
  GET /analysis/r2/compare?league=&season=&day=&home=&away=  -> head-to-head
  GET /analysis/r2/lessons?league=&season=  -> training-center lessons
"""
from __future__ import annotations

from datetime import date, datetime

from fastapi import APIRouter, HTTPException, Query

from app.analysis.r2_match_analysis import (
    ISTANBUL, LEAGUES, available_seasons, compare, evaluate, read_snapshot,
)
from app.api.bundesliga_r2_archive import BUCKET
from app.storage.r2 import R2ObjectStore

router = APIRouter(prefix="/analysis/r2", tags=["R2 match analysis"])


def load(league: str, season: str) -> list[dict]:
    if league not in LEAGUES or season not in available_seasons(league):
        raise HTTPException(422, detail="UNSUPPORTED_ARCHIVE_SCOPE")
    try:
        store = R2ObjectStore()
        try:
            if store.bucket != BUCKET:
                raise ValueError("ARCHIVE_BUCKET_MISMATCH")
            return read_snapshot(store, league, season)
        finally:
            store.client.close()
    except HTTPException:
        raise
    except ValueError as exc:
        # Distinguish read errors (propagate as 503) from empty data
        if str(exc).startswith("R2_READ_ERROR") or "SHA256" in str(exc) \
                or "MANIFEST" in str(exc) or "OBJECT" in str(exc) \
                or "SLICE" in str(exc) or "ARCHIVE" in str(exc):
            raise HTTPException(503, detail="VERIFIED_ARCHIVE_UNAVAILABLE") from exc
        raise
    except Exception as exc:
        raise HTTPException(503, detail="VERIFIED_ARCHIVE_UNAVAILABLE") from exc


@router.get("/teams")
def teams(league: str, season: str):
    rows = load(league, season)
    names = {row[side] for row in rows for side in ("home_team", "away_team")}
    fixtures = [{key: row[key] for key in ("id", "date", "home_team", "away_team")}
                for row in reversed(rows)]
    return {"teams": sorted(names, key=team_key), "fixtures": fixtures}


def team_key(name: str) -> str:
    import unicodedata
    return " ".join(unicodedata.normalize("NFKC", name).casefold().split())


@router.get("/compare")
def match_comparison(league: str, season: str, day: date,
                     home: str = Query(min_length=1, max_length=150),
                     away: str = Query(min_length=1, max_length=150)):
    now = datetime.now(ISTANBUL)
    if not team_key(home) or not team_key(away) or team_key(home) == team_key(away):
        raise HTTPException(422, detail="INVALID_COMPARISON_SCOPE")
    rows = load(league, season)
    names = {team_key(row[side]): row[side] for row in rows for side in ("home_team", "away_team")}
    if team_key(home) not in names or team_key(away) not in names:
        raise HTTPException(422, detail="UNKNOWN_ARCHIVE_TEAM")

    history, unavailable = history_for(league, season, rows)
    fixture = any(row["date"] == day.isoformat()
                  and team_key(row["home_team"]) == team_key(home)
                  and team_key(row["away_team"]) == team_key(away)
                  for row in rows)
    return {**compare(history, names[team_key(home)], names[team_key(away)], day, as_of=now),
            "fixture_in_archive": fixture,
            "unavailable_seasons": unavailable}


def history_for(league: str, season: str, target_rows: list[dict]):
    history = list(target_rows)
    unavailable = []
    for earlier in available_seasons(league):
        if earlier >= season:
            break
        try:
            history.extend(load(league, earlier))
        except HTTPException as exc:
            if exc.status_code != 503:
                raise
            unavailable.append(earlier)
    from app.analysis.r2_match_analysis import deduplicate
    return deduplicate(history), unavailable


@router.get("/lessons")
def historical_lessons(league: str, season: str):
    rows = load(league, season)
    history, unavailable = history_for(league, season, rows)
    today = datetime.now(ISTANBUL).date().isoformat()
    target_rows = [row for row in rows if row["date"] < today]
    from app.analysis.r2_match_analysis import evaluate
    return {**evaluate(target_rows, history),
            "unavailable_seasons": unavailable,
            "ml_training": False,
            "ml_note": "Makine öğrenimi eğitimi yapılmamıştır; kural tabanlı karşılaştırma.",
            "data_access_note": "Geçmiş değerlendirmelerde gelecek veri sızıntısı yoktur.",
            }
