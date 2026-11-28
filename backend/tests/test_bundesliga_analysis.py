"""Real SQLite fixture tests for the read-only Bundesliga team statistics."""
from datetime import date, datetime, timedelta, timezone
from uuid import uuid4

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.jobs.bundesliga_analysis import AnalysisBlocked, get_team_stats
from app.models import ActiveMatch, MatchResult

TEAM = "FC Bayern München"
START = datetime(2026, 8, 28, 18, 30, tzinfo=timezone.utc)


@pytest.fixture
def db():
    engine = create_engine("sqlite://")
    ActiveMatch.__table__.create(engine)
    MatchResult.__table__.create(engine)
    with Session(engine, expire_on_commit=False) as s:
        yield s
    engine.dispose()


def add_result(db, *, n=0, home=TEAM, away="VfB Stuttgart",
               home_score=5, away_score=1, verified=True, league="de.bl1",
               season="2026-2027"):
    dt = START + timedelta(days=n)
    m = ActiveMatch(id=uuid4(), provider="openligadb",
                    provider_match_id=str(83156+n), league_id=league,
                    league_name="Bundesliga", season=season,
                    home_team=home, away_team=away, start_time=dt,
                    status="FINISHED", expires_at=dt+timedelta(hours=32))
    db.add(m)
    db.flush()
    db.add(MatchResult(match_id=m.id, provider="openligadb",
                       status="FINAL", home_score=home_score,
                       away_score=away_score, result_source="OpenLigaDB",
                       verified_at=dt+timedelta(hours=2) if verified else None))
    db.commit()
    return m


def test_home_win_goals_are_not_double_counted(db):
    add_result(db)
    r = get_team_stats(TEAM, session=db)
    assert (r["played"], r["wins"], r["goals_for"], r["goals_against"]) == (1, 1, 5, 1)
    assert r["goal_difference"] == 4
    assert r["home_played"] == 1 and r["home_wins"] == 1
    assert r["form"] == ["W"]


def test_away_loss_and_form(db):
    add_result(db)
    add_result(db, n=1, home="VfB Stuttgart", away=TEAM, home_score=2, away_score=1)
    r = get_team_stats(TEAM, session=db)
    assert r["played"] == 2
    assert r["wins"] == r["losses"] == 1
    assert r["goals_for"] == 6 and r["goals_against"] == 3
    assert r["away_played"] == 1 and r["away_wins"] == 0
    assert r["form"] == ["L", "W"]


def test_excludes_unverified_and_other_leagues(db):
    add_result(db, verified=False)
    add_result(db, n=1, league="en.pl")
    add_result(db, n=2, season="2025-2026")
    r = get_team_stats(TEAM, session=db)
    assert r["played"] == 0
    assert "NO_VERIFIED_RESULTS" in r["warnings"]


def test_no_session_does_not_create_fake_database():
    r = get_team_stats(TEAM)
    assert r["session_available"] is False
    assert r["played"] == 0
    assert r["warnings"] == ["SQL_SESSION_UNAVAILABLE"]


def test_day_filter_excludes_intervening_dates(db):
    add_result(db, n=0)
    add_result(db, n=1)
    add_result(db, n=2)
    r = get_team_stats(TEAM, days=[date(2026, 8, 28), date(2026, 8, 30)], session=db)
    assert r["played"] == 2


def test_draw_home_away(db):
    add_result(db, home_score=1, away_score=1)
    r = get_team_stats(TEAM, session=db)
    assert r["draws"] == 1 and r["form"] == ["D"]


def test_form_last_five_newest_first(db):
    for n in range(6):
        add_result(db, n=n, home_score=2 if n % 2 else 0, away_score=1)
    r = get_team_stats(TEAM, session=db)
    assert r["played"] == 6
    assert r["form"] == ["W", "L", "W", "L", "W"]


def test_invalid_scope_rejected():
    with pytest.raises(AnalysisBlocked):
        get_team_stats("")
    with pytest.raises(AnalysisBlocked):
        get_team_stats(TEAM, days=[date(2026, 8, 28)] * 2)


def test_read_only_does_not_update_verified_at(db):
    m = add_result(db)
    before = db.query(MatchResult).filter(MatchResult.match_id == m.id).one().verified_at
    r = get_team_stats(TEAM, session=db)
    after = db.query(MatchResult).filter(MatchResult.match_id == m.id).one().verified_at
    assert r["played"] == 1
    assert before == after


def test_premier_league_and_la_liga_are_isolated_by_exact_league_and_season(db):
    """Neither aliases nor older-season data may leak into a new league scope."""
    add_result(db, n=-670, home=TEAM, away="Arsenal", league="en.pl",
               season="2024-2025", home_score=1, away_score=0)
    add_result(db, n=-669, home=TEAM, away="Barcelona", league="es.ll",
               season="2024-2025", home_score=0, away_score=2)
    add_result(db, n=4, home=TEAM, away="Real Madrid", league="es.ll",
               season="2026-2027", home_score=1, away_score=1)
    premier = get_team_stats(TEAM, session=db, league="en.pl", season="2024-2025")
    spain = get_team_stats(TEAM, session=db, league="es.ll", season="2024-2025")
    current_spain = get_team_stats(TEAM, session=db, league="es.ll", season="2026-2027")
    assert (premier["played"], premier["wins"], premier["goals_for"]) == (1, 1, 1)
    assert (spain["played"], spain["losses"], spain["goals_against"]) == (1, 1, 2)
    assert (current_spain["played"], current_spain["draws"]) == (1, 1)
    assert premier["league_id"] == "en.pl" and premier["season"] == "2024-2025"
    assert spain["league_id"] == "es.ll" and spain["season"] == "2024-2025"
    assert all(r["data_scope"] == "POSTGRESQL_ACTIVE_MATCHES_ONLY"
               for r in [premier, spain, current_spain])


def test_new_league_scope_empty_is_not_fake_coverage(db):
    add_result(db)
    result = get_team_stats("Arsenal", session=db, league="en.pl", season="2025-2026")
    assert result["played"] == 0 and result["form"] == []
    assert result["session_available"] is True
    assert "NO_VERIFIED_RESULTS" in result["warnings"]


def test_multi_league_rejects_unknown_leagues_and_seasons(db):
    for league, season in [
        ("fr.l1", "2026-2027"), ("en.pl1", "2026-2027"),
        ("en.pl", "2023-2024"), ("es.ll", "2027-2028"),
    ]:
        with pytest.raises(AnalysisBlocked):
            get_team_stats(TEAM, session=db, league=league, season=season)


def test_multi_league_read_does_not_update_verification(db):
    m = add_result(db, n=-670, league="en.pl", season="2024-2025")
    before = db.query(MatchResult).filter(MatchResult.match_id == m.id).one().verified_at
    assert get_team_stats(TEAM, session=db, league="en.pl", season="2024-2025")["played"] == 1
    after = db.query(MatchResult).filter(MatchResult.match_id == m.id).one().verified_at
    assert before == after


def test_multi_league_http_handler_calls_same_safe_reader(db):
    from app.api.bundesliga_analysis import league_team_performance
    add_result(db, n=-670, league="en.pl", season="2024-2025")
    result = league_team_performance(team=TEAM, league="en.pl",
                                     season="2024-2025", session=db)
    assert result["played"] == 1 and result["league_id"] == "en.pl"
    from fastapi import HTTPException
    with pytest.raises(HTTPException) as error:
        league_team_performance(team=TEAM, league="xx.unknown",
                                season="2024-2025", session=db)
    assert error.value.status_code == 422


def test_app_routes_register_one_legacy_and_one_multileague_handler():
    """App import + FastAPI route registration, not just isolated unit functions."""
    from app.main import app
    paths = [route.path for route in app.routes\n             if "team-performance" in getattr(route, "path", "")]
    assert paths.count("/api/v1/bundesliga/team-performance") == 1
    assert paths.count("/api/v1/league/performance/team-performance") == 1


def test_exact_team_name_no_partial_or_wildcard_merging(db):
    add_result(db, home=TEAM, away="VfB Stuttgart")
    assert get_team_stats("Bayer", league="de.bl1",
                          season="2026-2027", session=db)["played"] == 0
    assert get_team_stats("%", league="de.bl1",
                          season="2026-2027", session=db)["played"] == 0
    assert get_team_stats(TEAM, league="de.bl1",
                          season="2026-2027", session=db)["played"] == 1


def test_actual_legacy_and_multileague_routes_with_testclient():
    from fastapi.testclient import TestClient
    from app.main import app
    from app.api.match_center import read_db

    def offline():
        yield None

    app.dependency_overrides[read_db] = offline
    try:
        with TestClient(app) as client:
            old = client.get("/api/v1/bundesliga/team-performance",
                             params={"team": "FC Bayern München"})
            assert old.status_code == 200
            assert old.json()["league_id"] == "de.bl1"
            new = client.get("/api/v1/league/performance/team-performance",
                             params={"league": "en.pl", "season": "2025-2026",
                                     "team": "Arsenal"})
            assert new.status_code == 200
            assert new.json()["season"] == "2025-2026"
            assert new.json()["warnings"] == ["SQL_SESSION_UNAVAILABLE"]
            invalid = client.get("/api/v1/league/performance/team-performance",
                                 params={"league": "fr.l1", "season": "2025-2026",
                                         "team": "Arsenal"})
            assert invalid.status_code == 422
    finally:
        app.dependency_overrides.clear()
