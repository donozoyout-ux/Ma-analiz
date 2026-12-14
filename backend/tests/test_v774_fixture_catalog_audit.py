from datetime import date
from types import SimpleNamespace
import pytest
from app.jobs.v774_fixture_catalog_audit import resolve, fixture_rows, catalogue, season_for


def test_known_league_conflict():
    assert resolve("tr.1",[dict(id=23,name="Super Lig",country="Turkey")])[0] is None
    assert resolve("tr.1",[dict(id=11,name="Süper Lig",country="Türkiye")])[0]=="11"
    assert resolve("en.2",[dict(id=1,name="Premier League",country="England")])[0] is None


def test_catalogue_paginated():
    pages={0:dict(results=[dict(id=1)],count=2,next="next"),
           1:dict(results=[dict(id=2)],count=2,next=None)}
    provider=SimpleNamespace(_get=lambda path,params,use_cache:pages[params["offset"]])
    assert len(catalogue(provider))==2


def test_unknown_season_fails_closed():
    provider=SimpleNamespace(list_seasons=lambda native:[dict(id=1,start_date="2026-07-01",end_date="2027-06-01")])
    assert season_for(provider,"en.pl","1",date(2026,12,14)) is None


def test_scope_and_timezone():
    raw=dict(id=7,league_id=1,season_id=1058,event_date="2026-12-13T22:00:00Z",
             home_team="A",away_team="B",home_team_id=1,away_team_id=2,status="FINISHED")
    provider=SimpleNamespace(list_events=lambda **kwargs:dict(results=[raw],count=1,next=None))
    rows=fixture_rows(provider,"1","1058",date(2026,12,14))
    assert rows[0]["date"]=="2026-12-14"
    with pytest.raises(ValueError):
        fixture_rows(provider,"2","1058",date(2026,12,14))
    with pytest.raises(ValueError):
        fixture_rows(provider,"1","999",date(2026,12,14))
