from datetime import datetime,timedelta
from starlette.datastructures import QueryParams
from app.api.coupon_models import final_rows,match_id,IST
from app.api.public_views import allowed


def test_limits():
    day=datetime.now(IST).date()
    assert allowed('coupon-models',QueryParams(day=str(day)))
    path='local-archive/'+match_id(123)+'/coupon-final'
    assert allowed(path,QueryParams(day=str(day),league='en.pl'))
    assert not allowed(path,QueryParams(day=str(day),league='tr.1'))
    assert not allowed(path,QueryParams(day=str(day-timedelta(days=15)),league='en.pl'))


def test_exact_final():
    now=datetime(2026,12,17,22,tzinfo=IST)
    row=dict(id=123,league_id=1,season_id=1058,status='finished',home_team='A',away_team='B',
             event_date=(now-timedelta(hours=4)).isoformat(),home_score=0,away_score=0)
    def check(**kw):
        return final_rows(dict(count=1,results=[dict(row,**kw)]),'en.pl',now.date(),now)
    assert check()[match_id(123)]['score']==(0,0)
    for change in [dict(status='live'),dict(home_score=None),dict(league_id=5),dict(extra_time_score=[0,0]),dict(event_date=now.isoformat())]:
        assert not check(**change)


def test_coupon_technical_windows_use_team_side_and_cached_data(monkeypatch):
    from app.analysis.v9 import Game
    from app.api.v9_detail import DETAIL
    from app.api.coupon_models import cached_metrics
    games = [Game('2026-12-01','en.pl','A','B',(2,1),1,2,str(i),'2026-2027','') for i in range(5)]
    monkeypatch.setattr(DETAIL, 'cache', {g.event:dict(corners=(2,6),half_corners=(0,3),
        yellow=(1,3),red=(0,0),half_red=(0,0)) for g in games})
    metrics = cached_metrics([[(g,1) for g in games],[(g,0) for g in games]])
    for group in metrics:
        assert group['home_corners']['over4'] == 1
        assert group['away_corners']['over4'] == 0
        assert group['second_corners']['over4'] == 1
        assert group['cards']['over3'] == 1
        assert group['half_red']['over0'] == 0


def test_final_details_only_when_requested(monkeypatch):
    from app.api import coupon_models as c
    from app.api.v9_detail import DETAIL
    now=datetime(2026,12,17,22,tzinfo=IST)
    row=dict(id=123,league_id=1,season_id=1058,status='finished',home_team='A',away_team='B',
             event_date=(now-timedelta(hours=4)).isoformat(),home_score=2,away_score=0,
             home_team_id=1,away_team_id=2,home_score_ht=1,away_score_ht=0)
    uid=match_id(123)
    final=final_rows(dict(count=1,results=[row]),'en.pl',now.date(),now)[uid]
    monkeypatch.setattr(c,'_result',lambda *args:final)
    monkeypatch.setattr(DETAIL,'view',lambda samples:({'123':dict(corners=(2,6),yellow=(0,0))},'IDLE'))
    plain=c.result(uid,'en.pl',now.date())
    assert 'corners' not in plain and '_game' not in plain and plain['half']==(1,0)
    enriched=c.result(uid,'en.pl',now.date(),True)
    assert enriched['corners']==(2,6) and enriched['yellow']==(0,0) and 'red' not in enriched
    assert '_game' not in enriched
    path='local-archive/'+uid+'/coupon-final'
    assert allowed(path,QueryParams(day=str(datetime.now(IST).date()),league='en.pl',technical='1'))
    assert not allowed(path,QueryParams(day=str(datetime.now(IST).date()),league='tr.1',technical='1'))
