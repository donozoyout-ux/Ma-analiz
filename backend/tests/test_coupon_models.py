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
