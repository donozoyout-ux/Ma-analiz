import json
from app.analysis.local_europe import Europe
from app.jobs.v6_daily import settle_inbox

def row(day,lg,a,b,names=("A","B"),kind="bzzoiro"):
    return {"date":day,"league":lg,"home_team":names[0],"away_team":names[1],"home_identity":json.dumps([kind,a]),"away_identity":json.dumps([kind,b]),"home_score":2,"away_score":1}

def test_exact_bridge_and_future():
    rows=[row("2026-01-01","en.pl",1,2),row("2026-01-01","it.1",3,4,("C","D"))]
    rows += [row(f"2026-02-{i:02}","uefa.cl",1,3,("A","C")) for i in range(1,11)]
    e=Europe(rows,"2026-03-01")
    assert e.matched==10 and e.connected("en.pl","it.1")
    assert Europe(rows,"2026-02-05").matched==4
    assert e.compare(("en.pl","bzzoiro",1),("it.1","bzzoiro",3)) is None

def test_name_bridge_and_ambiguity():
    rows=[row("2026-01-01","en.pl",1,2),row("2026-01-01","it.1",3,4,("C","D"))]
    cup=row("2026-02-01","uefa.cl","a","c",("A","C"),"name")
    assert Europe(rows+[cup],"2026-03-01").matched==1
    rows.append(row("2026-01-02","es.1",5,6,("A","F")))
    assert Europe(rows+[cup],"2026-03-01").matched==0

def test_empty_inbox(tmp_path):
    assert settle_inbox(tmp_path,tmp_path/"ledger")=={"counts":{},"issues":[]}

def test_cup_model_gate_and_diagnostics():
    from app.analysis.local_europe import cup_test,cup_probs
    e=Europe([],"2026-12-09")
    d=e.diagnose(("es.1","bzzoiro",56),("it.1","bzzoiro",69))
    assert not d["eligible"] and "CUP_HISTORY_SHORT" in d["teams"][1]["reasons"]
    assert e.predict(("es.1","bzzoiro",56),("it.1","bzzoiro",69),cup_test([]))=={}
    assert abs(sum(cup_probs(100,2.5,"ELO_DIXON_COLES"))-1)<1e-9

def test_selection_uses_earlier_dates_only():
    from app.analysis.local_europe import cup_test
    samples=[{"date":f"2026-01-{i:02}","gap":100,"mean":2.5,"frequency":{0:20,1:10,2:10},"score":[2,0]} for i in range(1,26)]
    a=cup_test(samples)
    for s in samples[18:]:s["score"]=[0,3]
    b=cup_test(samples)
    assert a["selected"]==b["selected"]
    assert a["decision"]==b["decision"]=="INSUFFICIENT_OR_BASELINE"



def test_sparse_team_fallback_requires_connected_tested_leagues():
    from collections import Counter

    model = Europe([], "2026-12-09")
    home, away = ("en.pl", "bzzoiro", 1), ("it.1", "bzzoiro", 3)
    model.league_matches.update({"en.pl": 40, "it.1": 40})
    model.cup_totals = Counter({0: 20, 1: 10, 2: 10})
    model.goal_sum = 95
    validation = {"decision": "EXPERIMENTAL_CANDIDATE", "selected": "ELO_SHRUNK",
                  "holdout": {"ELO_SHRUNK": {"matches": 100}}}
    assert model.predict(home, away, {"league_fallback": validation}) == {}
    model.edges[("en.pl", "it.1")] = 40
    assert model.predict(home, away, {"league_fallback": {"decision": "INSUFFICIENT_OR_BASELINE"}}) == {}
    model.league_ratings.update({"en.pl": 1700, "it.1": 1400})
    assert 0 < model.league_gap("en.pl", "it.1") <= 300
    prediction = model.predict(home, away, {"league_fallback": validation})["1X2"]
    assert prediction["basis"] == "EUROPE_LEAGUE_FALLBACK"
    assert abs(sum(prediction["probabilities"]) - 1) < 1e-9
