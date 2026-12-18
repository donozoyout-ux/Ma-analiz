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


@pytest.mark.parametrize("key,native,season",[("tr.1",11,1539),("be.1",14,1327)])
def test_display_calendar_only(monkeypatch,key,native,season):
    item=dict(id=23,league_id=native,season_id=season,home_team_id=111,away_team_id=222,home_team='A',
              away_team='B',event_date='2026-12-18T17:00:00Z',status='NOTSTARTED')
    monkeypatch.setattr(c,'get_settings',lambda: SimpleNamespace(bzzoiro_api_key=True))
    monkeypatch.setattr(c,'BzzoiroProvider',lambda **kw: SimpleNamespace(
        close=lambda:None,list_events=lambda **args:dict(count=1,next=None,results=[item])))
    assert c.bsd_schedule(TODAY,key)==[dict(day=str(TODAY),time='20:00',home='A',away='B')]
    item['status']='CANCELLED'
    assert not c.bsd_schedule(TODAY,key)
    item['league_id']=12
    with pytest.raises(ValueError):
        c.bsd_schedule(TODAY,key)


@pytest.mark.parametrize("key,native,season",[("tr.1",11,1539),("be.1",14,1327),("nl.1",10,1268),("en.2",12,1111)])
def test_preview_uses_completed_scores_and_valid_halves(monkeypatch,key,native,season):
    rows=[dict(id=i,league_id=native,season_id=season,home_team_id=111,away_team_id=222,
               home_team="A",away_team="B",event_date=f"2026-12-{i:02}T17:00:00Z",
               status="FT",home_score=1,away_score=1,home_score_ht=0,away_score_ht=0) for i in range(10,19)]
    rows[-1].update(status="NOT_STARTED",home_score=9)
    monkeypatch.setattr(c,'get_settings',lambda: SimpleNamespace(bzzoiro_api_key=True))
    monkeypatch.setattr(c,'BzzoiroProvider',lambda **kw: SimpleNamespace(
        close=lambda:None,list_events=lambda **args:dict(count=len(rows),next=None,results=rows)))
    item=c.bsd_schedule(TODAY,key,preview=True)[0]
    assert item["preview"]["sample"]==[8,8]
    from app.api.season_display import detail
    report = detail(item['id'],key,item,{},False)
    assert report['teams'][0]['samples']['all-5']['form']['matches']==5
    assert report['teams'][0]['logo_url']=="https://sports.bzzoiro.com/img/team/111/"
    from app.api.v9_detail import DETAIL
    monkeypatch.setattr(DETAIL,"cache",{str(i):dict(corners=(0,4),yellow=(1,2),red=(0,0)) for i in range(10,18)})
    measured=detail(item['id'],key,item,{},False)['teams'][0]['samples']['all-10']['metrics']
    assert measured["Korner"]==dict(average=0,sample_size=8)
    assert measured["Tüm kartlar"]["average"]==3
    model = detail(item['id'],key,item,{},True,enrich=False)
    assert model["sample"]==[8,8] and model["simulation"]["trials"]==10000
    assert len(model["meetings"])==8
    assert item["halves"]==[8,0,2]
    for row in rows[:5]:
        row["home_score"]=None
    assert "preview" not in c.bsd_schedule(TODAY,key,preview=True)[0]
