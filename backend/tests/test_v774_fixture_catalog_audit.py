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


def test_research_only_explicit_and_tr_remains_blocked(monkeypatch):
    from app.jobs import v774_fixture_catalog_audit as a
    cat = [dict(id=12,name="Championship",country="England"),
           dict(id=11,name="Super Lig",country="Turkey")]
    monkeypatch.setattr(a,"catalogue",lambda provider:cat)
    monkeypatch.setattr(a,"public_bulletin",lambda day:[])
    monkeypatch.setattr(a,"season_for",lambda *args:"99")
    calls=[]
    def fixtures(provider,native,sid,day):
        calls.append(native)
        return []
    monkeypatch.setattr(a,"fixture_rows",fixtures)
    def run(probe):
        return {r["league"]:r for r in a.run(date(2026,12,14),None,{"requests":0},probe_new=probe)["leagues"]}
    assert run(False)["en.2"]["status"]=="CATALOGUE_ONLY_POLICY_REVIEW_REQUIRED"
    assert calls==[]
    report=run(True)
    assert calls==["12"]
    assert report["en.2"]["status"]=="RESEARCH_ONLY_FIXTURES_OBSERVED"
    assert report["en.2"]["existing_fixture_scope"] is False
    assert report["tr.1"]["blocked_by"]=="LOCAL_SOURCE_POLICY"
    assert report["tr.1"]["provider_fixture_query_attempted"] is False


def test_catalogue_confirmed_greece_and_german_second_division():
    from app.jobs.v774_fixture_catalog_audit import RESEARCH_IDS
    rows = [dict(id=24, name="Stoiximan Super League", country="Greece"),
            dict(id=94, name="2. Bundesliga", country="Germany"),
            dict(id=15, name="Super League", country="Switzerland")]
    assert resolve("gr.1", rows)[0] == RESEARCH_IDS["gr.1"] == "24"
    assert resolve("de.2", rows)[0] == RESEARCH_IDS["de.2"] == "94"
