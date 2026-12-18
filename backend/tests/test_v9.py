import pytest
from app.analysis.v9 import Game, examples, measurements, assess, simulate, strength, nearest
from app.api.v9_detail import verify, stats
from app.api.public_views import allowed
from starlette.datastructures import QueryParams


def game(i):
    return Game(f'2026-10-{i:02}', 'en.pl','A','B',(2,1),1,2,str(i),'2026-2027','2026-10-01T12:00:00Z')


def test_samples():
    s = [(game(i),1) for i in range(1,7)]
    extra = {str(i): dict(half_goals=(1,0),yellow=(0,0)) for i in range(1,6)}
    extra['6'] = dict(half_goals=(1,2),yellow=(1,2),corners=(0,0))
    m = measurements(s,extra)
    assert m['half_goals']['own']==0 and m['half_goals']['over0']==1 and m['half_goals']['n']==5
    assert m['second_goals']['own']==1 and m['corners']=={'n':1}
    assert 'red' not in m and 'cards' not in m
    assert not strength(s[:4])
    assert assess('x','en.pl','2026-11-01',[s,s[:4]],[])['simulation'] is None


def test_cutoff():
    pool=list(examples([(game(i).day,'A','B',2,1,1,2) for i in range(1,15)],'en.pl'))[::-1]
    assert len(pool)==9
    a = [(game(i),0) for i in range(1,6)]
    b = [(game(i),1) for i in range(1,6)]
    r=assess('x','en.pl','2026-10-11',[a,b],pool)
    assert r['eligible']==r['benchmark']['n']==5
    assert r['nearest_outcomes']==[1,0,0] and r['similar'][0]['distance']==0
    assert all(x['day']<'2026-10-11' for x in r['similar'])
    assert sum(r['simulation']['outcomes'])==10000
    assert r['simulation']==simulate('x',(2.,1.))


def test_identity():
    raw=dict(id=1,league_id=1,season_id=1058,event_date=game(1).kickoff,home_team_id=1,
             away_team_id=2,status='finished',home_score=2,away_score=1,home_score_ht=0,away_score_ht=0)
    assert verify(game(1),raw)=={'half_goals':(0,0)}
    for k in ('id','home_team_id','league_id','season_id','away_score'):
        with pytest.raises(ValueError):
            verify(game(1),{**raw,k:9})
    assert stats(dict(event_id=1,stats={'home':{'corner_kicks':0},'away':{'corner_kicks':2}}),'1')=={'corners':(0,2)}
    path='local-archive/00000000-0000-0000-0000-000000000000/insights'
    assert allowed(path,QueryParams('size=10&venue=away'))
    for args in ['size=100','team=id','day=2000-01-01','venue=home&venue=home']:
        assert not allowed(path,QueryParams(args))


def test_public_display_is_bound_and_read_only(monkeypatch):
    from app.main import app
    from fastapi.testclient import TestClient
    from app.api import v9_detail
    monkeypatch.setenv("MA_ANALIZ_R2_READ_ONLY", "1")
    client = TestClient(app)
    mid = '00000000-0000-0000-0000-000000000001'
    path = '/api/v1/local-archive/'+mid+'/insights'
    def display(match,day,size,venue,competition):
        assert (match,day,size,venue,competition)==(mid,None,5,'home','same')
        return dict(id=mid,metrics=[],raw='private',meetings=[])
    monkeypatch.setattr(v9_detail,'match_insights',display)
    result=client.get(path+'?size=5&venue=home&competition=same')
    assert result.json()==dict(id=mid,metrics=[],meetings=[])
    assert client.get(path+'?team=arbitrary').status_code==403
    assert client.post(path).status_code==405


def test_market_lines_share_trials_and_respect_missing_stats():
    r = simulate('market', (1.5, 1.25))
    assert 0 < r['home_by_two'] <= r['outcomes'][0]
    assert 0 < r['away_by_two'] <= r['outcomes'][2]
    assert 0 < r['over35'] < r['over25'] < r['over15'] < r['trials']
    sample = [(game(i), 0) for i in range(5)]
    extra = {str(i): dict(corners=(5, 5), yellow=(2, 2), red=(0, 0)) for i in range(5)}
    m = measurements(sample, extra)
    assert m['corners']['over9'] == 1 and m['corners']['over10'] == 0
    assert m['yellow']['over3'] == 1 and m['yellow']['over4'] == 0
    assert m['red']['over0'] == 0
    del extra['1']['red']
    assert measurements(sample, extra)['red'] == {'n': 4}


def test_cold_index_uses_only_current_league_before_cutoff(monkeypatch):
    from types import SimpleNamespace
    from app.api import v9_detail as d, coupon_models as c
    from app.analysis.v9 import Game
    archive = SimpleNamespace(parts=[dict(league='en.pl',season='2026-2027'),dict(league='de.bl1',season='2026-2027')])
    games = [Game(f"2026-09-{i:02}",'de.bl1',"A","B",(1,0),1,2,str(i),"2026-2027","") for i in range(9,1,-1)]
    monkeypatch.setattr(d.INDEX,"get",lambda a:([],[],0,'LOADING'))
    monkeypatch.setattr(c,"season_part",lambda a,i:(games,[]) if i==1 else ([],[]))
    monkeypatch.setattr(d.DETAIL,"view",lambda s:({},'IDLE'))
    target = dict(date='2026-09-08',league='de.bl1',home_team='A',away_team='B',
                  home_provider_team_id=1,away_provider_team_id=2)
    result = d.report(archive,'test',target,10,'all',False)
    assert result['state']=='EXPANDING' and result['sample']==[6,6]
    assert result['simulation']['trials']==10000 and result['latest']=='2026-09-07'
