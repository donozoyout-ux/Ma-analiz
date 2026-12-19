from types import SimpleNamespace
from datetime import datetime, timezone

from app.api import v9_detail as detail


def queue(monkeypatch):
    monkeypatch.setattr(detail, 'get_settings', lambda: SimpleNamespace(bzzoiro_api_key=True))
    monkeypatch.setenv("MA_ANALIZ_V9_TECH", "1")
    monkeypatch.setattr(detail, "Thread", lambda **kw: SimpleNamespace(start=lambda: None))
    q = detail.Details()
    q.day = datetime.now(timezone.utc).date()
    return q


def group(start, size):
    return [(SimpleNamespace(event=str(i), league='en.2'), 0) for i in range(start,start+size)]


def test_fair_prefetch_prioritizes_opened_fixture_without_duplicates(monkeypatch):
    q = queue(monkeypatch)
    windows = [group(i * 10, 6) for i in range(30)]
    assert q.view(windows,prefetch=True)[1] == "LOADING"
    assert len(q.pending) == 56
    assert ("290","") in q.pending
    q.view(windows,prefetch=True)
    assert q.prefetched == 56
    q.view([windows[-1]])
    assert all(g.event not in q.background for g,_ in windows[-1])
    assert len(q.pending) < 80
    q.pending.clear()
    q.running = False
    q.prefetched = 150
    assert q.view(windows,prefetch=True)[1] == "PAUSED"
    assert not q.pending
    assert q.view([group(800, 5)])[1] == "LOADING"


def test_limit_and_verified_zero(monkeypatch):
    q = queue(monkeypatch)
    q.used = detail.LIMIT
    q.cache['1'] = {'corners':(0,0)}
    extra,status=q.view([group(1,3)],prefetch=True)
    assert extra['1']['corners']==(0,0)
    assert status=='PAUSED' and not q.pending


def test_calendar_preparation_excludes_conflicts_and_future_dates(monkeypatch):
    from app.api import season_display, coupon_models as cm
    now=datetime(2026,12,19,12,tzinfo=timezone.utc)
    taken=[]
    monkeypatch.setattr(season_display,'lookup',lambda mid,day:(mid,{'_context':([], [1,2])}))
    monkeypatch.setattr(cm,'side_games',lambda games, team,venue: iter(group(10*team,10)))
    monkeypatch.setattr(detail.DETAIL,'view',lambda groups,prefetch: (taken.extend(groups),'LOADING'))
    rows=[dict(id=l,league_id=l,date='2026-12-19',kickoff_time='2026-12-19T18:00:00Z',
               status='NOT_STARTED') for l in ('en.2','nl.1','tr.1','en.pl')]
    rows.extend([dict(rows[0],schedule_conflict=True),dict(rows[0],date='2026-12-20')])
    assert cm.prepare_today(rows,now)=='LOADING'
    assert list(map(len,taken))==[6]*6


def test_only_aggregate_and_upcoming_frozen_choices_are_public():
    from app.api.v107_tracking import project, IST
    now=datetime(2026,12,19,10,tzinfo=IST)
    counts=dict(correct=2,incorrect=1,pending=4,secret='private')
    periods={k:dict(overall=counts,leagues={'en.pl':counts},coupons=counts) for k in ('1','7','30','90')}
    fixture=dict(id='a',day='2026-12-19',home='A',away='B',league='en.pl',
                 kickoff='2026-12-19T12:00:00+03:00',locked=now.isoformat(),
                 primary=dict(market='BTTS',index=1,percent=65))
    doc=dict(schema=1,at=now.isoformat(),rows={'a':fixture},coupons={'private':[]},summary=periods)
    data=project(doc,now)
    assert 'private' not in str(data)
    assert data['decisions']['a']['label']=='Karşılıklı gol var'
    assert project(doc,now.replace(hour=12))['decisions']=={}


def test_daily_rate_uses_match_day_and_counts_only_primary_decisions():
    from app.api.v107_tracking import project, IST
    now = datetime(2026,12,19,22,tzinfo=IST)
    zero = dict(correct=0, incorrect=0, pending=0)
    periods = {k:dict(overall=zero, leagues={}, coupons=zero) for k in ('1','7','30','90')}
    rows = {}
    for i, outcome in enumerate([True]*9 + [False]*3 + [None]*12):
        rows[str(i)] = dict(id=str(i), day='2026-12-19', league='en.2' if i<9 else 'tr.1',
            locked='2026-12-19T09:00:00+03:00', kickoff='2026-12-19T12:00:00+03:00',
            result=dict(won=outcome), alternatives=[dict(won=True)])
    rows["old"] = dict(id="old",day="2026-12-18",league="en.2",result=dict(won=False))
    doc = dict(schema=1,at=now.isoformat(),rows=rows,summary=periods)
    daily = project(doc, now)["history"]
    assert daily["2026-12-19"]["overall"] == dict(correct=9,incorrect=3,pending=12)
    assert daily["2026-12-19"]["leagues"]["en.2"]["correct"] == 9
    assert daily["2026-12-18"]["overall"]["incorrect"] == 1
    assert project(doc, now.replace(day=20))["history"] == daily
