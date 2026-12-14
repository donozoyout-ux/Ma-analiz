from datetime import datetime, timedelta, timezone
from copy import deepcopy
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from app.analysis.v75 import choose, cycle, stats
from app.jobs import v75, v6610_daily
from app.jobs.v75_rehearse import Local
from app.storage import v68
from test_v68_release import stage, seed, DAY

NOW = datetime(2026,12,14,12,tzinfo=timezone.utc)
START = (NOW+timedelta(hours=1)).isoformat()
DAY0 = str(NOW.date())


def inputs():
    row=dict(id="m",date=DAY0,kickoff_time=START,status="SCHEDULED",score=None,
             source_observed_at=NOW.isoformat())
    cards=[dict(key=k,values=v,samples=[20,20]) for k,v in
           [("1x2",[.7,.2,.1]),("o25",[.2,.8]),("btts",[.7,.3])]]
    analysis=dict(match_id="m",kickoff=START,cards=cards,created_at=NOW.isoformat(),publishable=False)
    state=dict(days={DAY0:[row]},analyses={"m":analysis})
    metrics=dict(n=200,raw=.25,calibrated=.20,raw_log=.68,calibrated_log=.65)
    cal=dict(method="platt-v2",as_of=NOW.isoformat(),bins={"1x2/7":[75,100],"o25/8":[85,100],"btts/7":[67,100]},
             scores={c["key"]:dict(**metrics,validation=metrics,params=[0,1],accepted=True,training=350) for c in cards})
    prices={"m":[dict(observed_at=NOW.isoformat(),provider_last_polled_at=NOW.isoformat(),
                      odds=dict(over_25_goals=1.8,home_win=2))]}
    return state,cal,prices


def test_lock_and_leakage():
    state,cal,prices=inputs()
    row=state["days"][DAY0][0]
    analysis=state["analyses"]["m"]
    assert not choose(row,analysis,cal,NOW+timedelta(hours=1))
    assert not choose(dict(row,score=[0,0]),analysis,cal,NOW)
    assert not choose(row,analysis,dict(cal,as_of=START),NOW)
    assert not choose(row,analysis,dict(cal,bins={}),NOW)
    book=cycle({},state,cal,prices,NOW)
    frozen=deepcopy(book)
    assert len(book["records"]["m"]["picks"])==3
    assert book["records"]["m"]["picks"][0]["key"]=="o25"
    assert cycle(book,state,dict(cal,bins={}),prices,NOW)==frozen
    assert stats(book,NOW.date())["1"]["rate"] is None


@pytest.mark.parametrize("score,expected", [([1,2],"correct"),([1,0],"wrong"),(None,"void")])
def test_settlement_and_paper(score,expected):
    state,cal,prices=inputs()
    book=cycle({},state,cal,prices,NOW)
    assert len(book["coupons"][DAY0]["legs"])==1
    end=NOW+timedelta(hours=4)
    row=state["days"][DAY0][0]
    row.update(status="FINISHED" if score else "CANCELLED",score=score)
    if score:
        cycle(book,state,cal,prices,end)
        assert book["records"]["m"]["results"][0]=="pending"
        state.update(settlements={"m":{}},outcomes={"m":dict(match_id="m",regulation_verified=True,
            score=score,observed_at=end.isoformat(),source_receipts=[
                dict(source=k,score=score,sha256=k*64) for k in ("a","b")])})
    cycle(book,state,cal,prices,end)
    assert book["coupons"][DAY0]["status"]==expected
    for n,w in (("1",1),("7",7),("30",30)):
        assert stats(book,NOW.date())[n][expected]==1
        s=stats(book,NOW.date()+timedelta(days=w))
        assert s[n][expected]==0 and s["0"][expected]==1


def test_private_dedupe(tmp_path):
    calls=[]
    summary=stats({},NOW.date())
    send=lambda user,text:calls.append((user,text))
    assert not v75.notify(tmp_path,DAY0,summary,-1,send)
    assert not v75.notify(tmp_path,DAY0,summary,1)
    assert v75.notify(tmp_path,DAY0,summary,1,send)
    assert not v75.notify(tmp_path,DAY0,summary,1,send)
    assert len(calls)==1 and "kupon" not in calls[0][1].lower()


def test_release_retries_and_last_good(tmp_path):
    signer=Ed25519PrivateKey.generate()
    store=Local()
    day=DAY
    v6610_daily.checkpoint(tmp_path/"state.json",dict(days={day:[]},predictions={}))
    prepared=v75.stage(tmp_path,tmp_path/"proof",{},datetime.fromisoformat(day+"T12:00:00+00:00"))
    def build():
        return v75.release(tmp_path/"proof",prepared,None,signer)
    plan,files=build()
    assert v75.sync(store,plan,files)==len(files)
    assert v75.sync(store,*build())==0
    reader=v68.Reader(seed(),signer.public_key().public_bytes_raw().hex())
    good=reader.poll(store)
    assert "v75" in good
    path,raw=v68.manifest(tmp_path/"proof",prepared[1],reader.version+1,signer,
                          supplement=dict(prepared[2],book="a"*64))
    store.put_object_if_absent(path,raw,content_type="application/json")
    assert reader.poll(store) is good
    corrupt=dict(files)
    corrupt[plan["index"]]=b"bad"
    with pytest.raises(ValueError):
        v75.sync(store,plan,corrupt)


def test_recheck_technical():
    row=dict(id="m",status="FINISHED",referee=None)
    s=dict(days={DAY0:[row]},predictions={},settlements={})
    assert v6610_daily.review_days(s,NOW.date(),technical_review=True)==[DAY0]


def test_halftime():
    from app.jobs.v666_daily import halftime
    game=dict(home_score_ht=0,away_score_ht=1,home_score=2,away_score=1,status="finished")
    assert halftime(game)==[0,1]
    for bad in [dict(away_score_ht=2),dict(home_score_ht=None),dict(status="live")]:
        assert halftime(dict(game,**bad)) is None


def test_combined_tick(tmp_path,monkeypatch):
    folder=tmp_path/"proof"
    folder.mkdir()
    v6610_daily.checkpoint(folder/"cal.json",dict(method="platt-v2"))
    v6610_daily.checkpoint(tmp_path/"state.json",dict(days={DAY0:[]},predictions={}))
    calls=[]
    monkeypatch.setattr(v75.daily,"clock",lambda:NOW)
    monkeypatch.setattr(v75.daily,"tick",lambda *a,**kw:calls.append("daily") or dict(status="OK",r2={}))
    monkeypatch.setattr(v75.v671_daily,"stage",lambda *a:calls.append("stage"))
    monkeypatch.setattr(v75.odds,"tick",lambda *a,**kw:calls.append("odds") or dict(status="LOCAL_OK"))
    assert v75.local_tick(tmp_path,folder,"offline")["production_writes"]==0
    assert calls==["daily","stage","odds"]
    key=Ed25519PrivateKey.generate()
    store=Local()
    assert v75.pending(folder,key)["writes"]==0
    assert v75.pending(folder,key,store)["writes"]==4
    assert v75.pending(folder,key,store)["writes"]==0
    with pytest.raises(PermissionError):
        v75.pending(folder,key,object())


def test_no_qualifying_price():
    state,cal,_=inputs()
    assert not cycle({},state,cal,{},NOW)["coupons"]


def test_validation_gate_and_no_retrofit():
    from app.analysis.v75 import validate_market
    train=[(.7, int(i%10<6)) for i in range(400)]
    good=validate_market(train,train,train)
    bad=validate_market(train,train,[(.7,1)]*200)
    assert good["accepted"] and not bad["accepted"]
    assert bad["params"]==good["params"]
    state,cal,prices=inputs()
    frozen=cycle({},state,cal,prices,NOW)
    original=deepcopy(frozen)
    cal["scores"]["o25"]=bad
    fresh=cycle({},state,cal,prices,NOW)
    assert all(p["key"]!="o25" for p in fresh["records"]["m"]["picks"])
    assert cycle(frozen,state,cal,prices,NOW)==original
    assert not cycle({},state,dict(cal,method="legacy"),prices,NOW)["records"]


def test_pl_crosscheck_requires_native_id_and_name():
    match=dict(provider="openligadb",league_id="en.pl",season="2026-2027",
               home_team="FC Arsenal",away_team="AFC Bournemouth",home_source_id=2617,away_source_id=2942)
    assert v6610_daily.verified_pair(match)==(18,2)
    for change in (dict(home_source_id=370),dict(home_team="Liverpool"),dict(season="2025-2026"),
                   dict(provider="bzzoiro"),dict(league_id="uefa.cl")):
        with pytest.raises(ValueError):
            v6610_daily.verified_pair(dict(match,**change))


def test_historical_regulation_only():
    from app.archive.v75_score_audit import confirmed
    rows=[(f"2025-01-{i:02d}","Home","Away",1,0) for i in range(1,12)]
    final=dict(resultTypeID=2,resultTypeKind="After90Minutes",pointsTeam1=1,pointsTeam2=0)
    events=[dict(leagueId=123,leagueSeason=2024,matchDateTimeUTC=d+"T12:00:00Z",
                 team1=dict(teamId=1,teamName=h),team2=dict(teamId=2,teamName=a),
                 matchIsFinished=True,matchResults=[final]) for d,h,a,*_ in rows]
    events[0]["matchResults"]=[dict(final,resultTypeKind="AfterExtraTime")]
    events[1]["matchResults"]=[dict(final,pointsTeam1=0)]
    events.append(events[2])
    evidence=list(confirmed(rows,events,123,2024))
    assert len(evidence)==9 and sum(e["agrees"] for e in evidence)==8
