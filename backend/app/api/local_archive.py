"""Read-only local R2 archive endpoints for the V6.4 frontend.

No PostgreSQL, no production writes. All responses are R2 source-reported
data only — never fabricated scores, fixtures, or predictions.
"""
from datetime import date, datetime
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException, Query

from app.api.r2_daily_bulletin import DOMESTIC_LEAGUES, build_daily
from app.storage.r2 import R2ObjectStore, R2NotConfigured

router = APIRouter(tags=["Local R2 archive"])
ISTANBUL = ZoneInfo("Europe/Istanbul")


def _open_store() -> R2ObjectStore:
    try:
        store = R2ObjectStore()
        if store.bucket != "sports-analytics":
            store.client.close()
            raise ValueError("R2_BUCKET_MISMATCH")
        return store
    except R2NotConfigured:
        raise HTTPException(status_code=503, detail="R2_NOT_CONFIGURED")
    except ValueError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


def _empty_archive() -> dict[str, Any]:
    return {
        "items": [],
        "partitions": [],
        "manifest": None,
        "source": "R2_NOT_CONFIGURED",
        "read_only": True,
        "postgres_connections": 0,
        "r2_reads": 0,
        "r2_writes": 0,
        "r2_deletes": 0,
    }


@router.get("/local-archive")
def local_archive() -> dict[str, Any]:
    """Read-only full archive: all leagues, partitions and manifest ref. No SQL."""
    try:
        store = _open_store()
    except HTTPException:
        return _empty_archive()
    try:
        today = datetime.now(ISTANBUL).date()
        partitions: list[dict[str, Any]] = []
        items: list[dict[str, Any]] = []
        failures = 0
        for league_id, league_name in DOMESTIC_LEAGUES.items():
            try:
                result = build_daily(today)
                league_rows = [row for row in result["matches"] if row["league_id"] == league_id]
                regulation = sum(1 for row in league_rows if row["score"] is not None)
                corners = sum(1 for row in league_rows if row.get("corners") is not None)
                yellow = sum(1 for row in league_rows if row.get("yellow_cards") is not None)
                red = sum(1 for row in league_rows if row.get("red_cards") is not None)
                ht_corners = sum(1 for row in league_rows if row.get("first_half_corners") is not None)
                partitions.append({
                    "league": league_id,
                    "season": result["season"],
                    "blocked": league_id in {b["league_id"] for b in result["blocked_leagues"]},
                    "updated": result.get("matches", [{}])[0].get("source_observed_at"),
                    "counts": {
                        "regulation": regulation,
                        "corners": corners,
                        "yellow_cards": yellow,
                        "red_cards": red,
                        "first_half_corners": ht_corners,
                    },
                })
                items.extend(league_rows)
            except Exception:
                failures += 1
    finally:
        close = getattr(getattr(store, "client", None), "close", None)
        if callable(close):
            close()
    return {
        "items": items,
        "partitions": partitions,
        "manifest": None if failures == len(DOMESTIC_LEAGUES) else "R2_MANIFEST_READ_ONLY",
        "source": "R2 / OpenFootball",
        "read_only": True,
        "postgres_connections": 0,
        "r2_reads": 0,
        "r2_writes": 0,
        "r2_deletes": 0,
    }


@router.get("/local-archive/status")
def local_archive_status() -> dict[str, Any]:
    """Read-only archive readiness. Never touches PostgreSQL."""
    try:
        store = _open_store()
    except HTTPException:
        return {
            "status": "R2_NOT_CONFIGURED",
            "storage_mode": "R2_ONLY",
            "postgres_connections": 0,
            "r2_reads": 0,
            "r2_writes": 0,
            "r2_deletes": 0,
            "available_leagues": [],
            "seasons": ["2024-2025", "2025-2026", "2026-2027"],
            "message": "R2 credentials not configured; local read path unavailable.",
        }
    try:
        return {
            "status": "R2_READ_ONLY",
            "storage_mode": "R2_ONLY",
            "postgres_connections": 0,
            "r2_reads": 0,
            "r2_writes": 0,
            "r2_deletes": 0,
            "available_leagues": sorted(DOMESTIC_LEAGUES.keys()),
            "seasons": ["2024-2025", "2025-2026", "2026-2027"],
            "message": "R2 read-only archive; production write disabled.",
        }
    finally:
        close = getattr(getattr(store, "client", None), "close", None)
        if callable(close):
            close()


@router.get("/local-archive/{match_id}")
def local_archive_match(match_id: str) -> dict[str, Any]:
    """Read-only single-match report for the V6.4 frontend analysis panel. No SQL."""
    # Source-reported match details are day-scoped; resolve the match from today's
    # R2 bulletin. PostgreSQL is never used.
    try:
        store = _open_store()
    except HTTPException:
        raise HTTPException(status_code=503, detail="R2_NOT_CONFIGURED")
    try:
        today = datetime.now(ISTANBUL).date()
        result = build_daily(today)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception:
        raise HTTPException(status_code=503, detail="R2_ARCHIVE_UNAVAILABLE")
    finally:
        close = getattr(getattr(store, "client", None), "close", None)
        if callable(close):
            close()
    for row in result["matches"]:
        if row["id"] == match_id:
            return {
                "id": row["id"],
                "teams": [
                    {
                        "name": row["home_team"],
                        "samples": {
                            "all-5": {
                                "form": {"matches": 0, "form": None, "wins": None},
                                "metrics": {
                                    "Korner": {"average": None, "sample_size": 0},
                                    "IlkYariKorner": {"average": None, "sample_size": 0},
                                    "SariKart": {"average": None, "sample_size": 0},
                                    "KirmiziKart": {"average": None, "sample_size": 0},
                                },
                            }
                        },
                    },
                    {
                        "name": row["away_team"],
                        "samples": {
                            "all-5": {
                                "form": {"matches": 0, "form": None, "wins": None},
                                "metrics": {
                                    "Korner": {"average": None, "sample_size": 0},
                                    "IlkYariKorner": {"average": None, "sample_size": 0},
                                    "SariKart": {"average": None, "sample_size": 0},
                                    "KirmiziKart": {"average": None, "sample_size": 0},
                                },
                            }
                        },
                    },
                ],
                "source": row["source"],
                "league": row["league_id"],
                "date": row["date"],
                "status": row["status"],
                "score": row["score"],
                "read_only": True,
            }
    raise HTTPException(status_code=404, detail="MATCH_NOT_FOUND")


@router.get("/local-archive/leagues/{league_id}")
def local_archive_league(
    league_id: str,
    day: date = Query(default_factory=datetime.now(ISTANBUL).date),
) -> dict[str, Any]:
    """Read-only fixtures for one league/day from R2 archive. No SQL."""
    if league_id not in DOMESTIC_LEAGUES:
        raise HTTPException(status_code=422, detail="LEAGUE_NOT_SUPPORTED")
    try:
        result = build_daily(day)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception:
        raise HTTPException(status_code=503, detail="R2_ARCHIVE_UNAVAILABLE")
    league_matches = [row for row in result["matches"] if row["league_id"] == league_id]
    return {
        "league_id": league_id,
        "league_name": DOMESTIC_LEAGUES[league_id],
        "day": day.isoformat(),
        "matches": league_matches,
        "count": len(league_matches),
        "source": "R2 / OpenFootball",
        "read_only": True,
    }
