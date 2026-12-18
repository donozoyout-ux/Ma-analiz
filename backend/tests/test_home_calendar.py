from datetime import date
from types import SimpleNamespace

import pytest
from starlette.datastructures import QueryParams
from app.api import home_calendar as c
from app.api.public_views import allowed
from app.jobs.european_league_r2 import source_block

TODAY=date(2026,12,18)


def test_calendar_has_fixed_scope():
    assert allowed('home-calendar', QueryParams())
    assert not allowed('home-calendar', QueryParams(day='2026-12-18'))
    assert source_block('tr.1', '2026-2027')=='BLOCKED_SOURCE_LICENSE'


@pytest.mark.parametrize('league,clock',[('en.2','23:00'),('nl.1','22:00')])
def test_istanbul_dates(monkeypatch,league,clock):
    name,zone,_=c.OPEN[league]
    monkeypatch.setitem(c.OPEN,league,(name,zone,3))
    rows=[dict(team1=t,team2='Away',date=str(TODAY),time=v) for t,v in [('A','20:00'),('B',None),('C','23:45')]]
    body=dict(name=name,matches=rows)
    items=c.parse_open(league,body,TODAY)
    assert items[0]['time']==clock and items[1]['time'] is None and items[2]['day']=='2026-12-19'
    rows[2]['team1']='A'
    with pytest.raises(ValueError):
        c.parse_open(league,body,TODAY)


def test_turkish_calendar_only(monkeypatch):
    item=dict(id=23,league_id=11,season_id=1539,home_team_id=111,away_team_id=222,home_team='A',
              away_team='B',event_date='2026-12-18T17:00:00Z',status='NOTSTARTED')
    monkeypatch.setattr(c,'get_settings',lambda: SimpleNamespace(bzzoiro_api_key=True))
    monkeypatch.setattr(c,'BzzoiroProvider',lambda **kw: SimpleNamespace(
        close=lambda:None,list_events=lambda **args:dict(count=1,next=None,results=[item])))
    assert c.turkey(TODAY)==[dict(day=str(TODAY),time='20:00',home='A',away='B')]
    item['status']='CANCELLED'
    assert not c.turkey(TODAY)
    item['league_id']=12
    with pytest.raises(ValueError):
        c.turkey(TODAY)
