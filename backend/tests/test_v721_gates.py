from datetime import date, datetime, timezone
from types import SimpleNamespace

import pytest
from app.api import local_archive as api
from app.jobs import v6610_daily
from app.jobs.v72_freeze import attach_identity


@pytest.mark.parametrize("field", ["id","league_id","season_id","event_date","home_team","away_score","away_team_id"])
def test_identity_requires_event_proof(field):
    row = dict(provider="bzzoiro",provider_match_id="1",league_id="7",league="uefa.cl",provider_season="1112",
               kickoff_utc=datetime(2026,8,1,tzinfo=timezone.utc),home_team="A",away_team="B",
               home_score=0,away_score=2,status="FINISHED")
    event = dict(id=1,league_id=7,season_id=1112,event_date=row["kickoff_utc"].isoformat(),status="finished",
                 home_team="A",away_team="B",home_team_id=12,away_team_id=34,home_score=0,away_score=2)
    wrong = {"event_date":"2026-08-02T00:00:00Z","away_team_id":12}.get(field,999)
    assert not attach_identity(row,(dict(event,**{field:wrong}),"a"*64))
    assert "home_provider_team_id" not in row
    assert attach_identity(row,(event,"a"*64))
    assert (row["home_provider_team_id"],row["away_provider_team_id"]) == (12,34)


def test_daily_candidate_profile_keeps_signed_forecast(monkeypatch):
    day = date(2026,12,13)
    fixture = dict(id="m",date=day.isoformat(),league_id="en.pl",season="2026-2027",home_team="A",away_team="B",
                   home_provider_team_id=1,away_provider_team_id=2,source="bzzoiro",status="SCHEDULED",
                   kickoff_time="2026-12-13T18:00:00Z")
    frozen = dict(kickoff=fixture["kickoff_time"],cards=[{"values":[0.2,0.8]}])
    state = dict(analyses={"m":frozen},predictions={"m":{"payload":{"forecast":dict(
        archive_sha256="original",model="frozen",model_sha256="model")}}})
    monkeypatch.setattr(api.v6610,"enabled",lambda:True)
    monkeypatch.setattr(api,"nearby_fixtures",lambda *_:dict(matches=[fixture]))
    monkeypatch.setattr(v6610_daily,"web_state",lambda:state)
    monkeypatch.setattr(api,"_candidate",lambda:SimpleNamespace(pin="current"))
    monkeypatch.setattr(api,"archive_data",lambda:pytest.fail("legacy path"))
    monkeypatch.setattr(api.v72_views,"related",lambda a,t:[a.pin])
    monkeypatch.setattr(api,"profile",lambda rows,target,side,now:{"name":target[side+"_team"],"sample_rows":list(rows)})
    result = api.local_archive_match("m",day)
    assert result["teams"] == [{"name":"A","sample_rows":["current"],"logo_url":"https://sports.bzzoiro.com/img/team/1/"},
                               {"name":"B","sample_rows":["current"],"logo_url":"https://sports.bzzoiro.com/img/team/2/"}]
    assert result["manifest"] == "current"
    assert result["analysis"]["technical_manifest"] == api.v6610.HISTORY_SHA
    assert result["analysis"]["original_manifest"] == "original"
    assert result["analysis"]["cards"] == frozen["cards"]
    assert "technical_manifest" not in frozen
