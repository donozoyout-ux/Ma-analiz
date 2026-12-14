from datetime import datetime, timezone
from uuid import NAMESPACE_URL,uuid5
from copy import deepcopy
import pytest
from app.jobs import v79_result_rehearsal as r

def test_result_identity(monkeypatch):
    monkeypatch.setattr(r,"scope",lambda *args:("1","1058"))
    now=datetime(2026,12,14,22,tzinfo=timezone.utc)
    mid=str(uuid5(NAMESPACE_URL,"ma-analiz/bzzoiro/match/123"))
    row=dict(id=mid,source="bzzoiro",source_match_id="123",league_id="en.pl",season="2026-2027",
        provider_season_id=1058,kickoff_time="2026-12-14T19:00:00+00:00",
        home_provider_team_id=1,away_provider_team_id=2,home_team="A",away_team="B",status="NOT_STARTED")
    p=dict(match_id=mid,league="en.pl",kickoff=row["kickoff_time"],created_at="2026-12-14T18:00:00+00:00",
           home_team="A",away_team="B")
    raw=dict(id=123,league_id=1,season_id=1058,event_date=row["kickoff_time"],
             home_team_id=1,away_team_id=2,status="finished",home_score=0,away_score=2)
    assert r.check(row,p,raw,now)==[0,2]
    assert r.check(row,p,dict(raw,status="2nd_half"),now) is None
    for change in [dict(away_team_id=3),dict(home_score=None),dict(home_score=True),dict(season_id=99)]:
        with pytest.raises(ValueError):
            r.check(row,p,dict(raw,**change),now)
    with pytest.raises(ValueError):
        r.check(dict(row,status="FINISHED",score=[1,2]),p,raw,now)
