import json
from app.analysis.local_model_selection import distribution,nb_over,tournament
from app.analysis.local_calibration import total_over

def row(i):
    return {"date":f"2026-01-{i:02}","league":"de.bl1","home_identity":json.dumps(["bzzoiro",1]),"away_identity":json.dumps(["bzzoiro",2]),"home_team":"A","away_team":"B","home_score":i%3,"away_score":i%2,"home_corners":5,"away_corners":5,"home_yellow_cards":2,"away_yellow_cards":1,"home_red_cards":0,"away_red_cards":0}

def test_distribution_and_nb():
    for rho in (0,-.08):
        p=distribution(1.4,1.1,rho)
        assert abs(sum(p["1X2"])-1)<1e-10
        assert all(0<=v<=1 for v in [*p["1X2"],p["BTTS"],p["OVER_2_5"]])
    assert nb_over(0,0,0)==0
    assert nb_over(3,3,2)==total_over(3,2)
    assert 0<nb_over(3,9,2)<1

def test_common_holdout_future_exclusion_and_gate():
    rows=[row(i) for i in range(1,26)]
    result=tournament(rows,"2026-01-26")
    assert result==tournament(rows+[row(27)],"2026-01-26")
    for market in result["markets"].values():
        assert market["equal_samples"]
        assert len({x["matches"] for x in market["holdout"].values()})==1
        assert market["decision"]=="BASELINE_OR_INSUFFICIENT"
    assert result["markets"]["1X2"]["holdout"]["DIXON_COLES"]["matches"]==5
    assert "NEG_BINOM" in result["markets"]["CORNERS_OVER_9.5"]["holdout"]

def test_holdout_does_not_select_candidate():
    rows=[row(i) for i in range(1,26)]
    original=tournament(rows,"2026-01-26")
    for r in rows[20:]:r["home_score"]=9
    altered=tournament(rows,"2026-01-26")
    assert {k:v["validation_selected"] for k,v in original["markets"].items()}=={k:v["validation_selected"] for k,v in altered["markets"].items()}
