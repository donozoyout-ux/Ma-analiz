from threading import Event
from datetime import datetime, timedelta
from app.jobs import private_coupon as bot


def test_valid_and_exclusions():
    now = datetime(2026,12,18,14,30,tzinfo=bot.IST)
    kick = (now+timedelta(hours=3)).isoformat()
    rows = [dict(id=i,status="NOT_STARTED",kickoff_time=kick,league_id="en.pl",
                 home_team="A"+str(i),away_team="B"+str(i)) for i in (1,2)]
    items = [dict(id=i,kickoff=kick,league="en.pl",home="A"+str(i),away="B"+str(i),sample=[5,10],
                  simulation=dict(trials=10000,outcomes=[5500,2500,2000])) for i in (1,2)]
    quotes = {i:dict(latest=dict(provider_last_polled_at=now.isoformat(),observed_at=now.isoformat(),
                     odds=dict(home_win=2))) for i in (1,2)}
    def pick():
        return bot.choose(rows,items,quotes,now)
    assert "4.00" in pick()
    quotes[1]["latest"]["odds"]["home_win"]=2.001
    assert not pick()
    quotes[1]["latest"]["odds"]["home_win"]=1.5
    assert "3.00" in pick()
    for flag,value in [("status","LIVE"),("schedule_conflict",True),("home_team","C"),("score",[0,0])]:
        old = rows[0].get(flag)
        rows[0][flag]=value
        assert not pick()
        rows[0][flag]=old
    items[0]["sample"]=[4,7]
    assert not pick()
    items[0]["sample"]=[5,7]
    quotes[1]["latest"]["provider_last_polled_at"]=(now-timedelta(hours=9)).isoformat()
    assert not pick()


def test_private_once(monkeypatch,tmp_path):
    sent = []
    target = dict(type="group",id=1)
    def fake(token,method,payload):
        if method=="getChat":
            return target
        sent.append(payload)
        return {"message_id":22}
    monkeypatch.setattr(bot,"telegram",fake)
    monkeypatch.setattr(bot,"build",lambda stop:"Sanal kupon")
    def send(chat="1"):
        return bot.deliver("dummy",chat,Event(),tmp_path)
    assert send("-1")==send()=="PRIVATE_UNAVAILABLE"
    target["type"]="private"
    assert send("2")=="PRIVATE_UNAVAILABLE"
    assert not sent
    assert send()=="SENT"
    assert send()=="ALREADY_ATTEMPTED"
    assert len(sent)==1 and sent[0]["chat_id"]=="1"
