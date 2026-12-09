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
