from app.analysis.local_calibration import calibration,bridge,total_over
from app.analysis.local_rating import comment
import json

def row(day,league="de.bl1"):
    return {"date":day,"league":league,"home_identity":json.dumps(["bzzoiro",1]),"away_identity":json.dumps(["bzzoiro",2]),"home_team":"A","away_team":"B","home_score":2,"away_score":0,"home_corners":5,"away_corners":5,"home_yellow_cards":2,"away_yellow_cards":2}

def test_holdout_and_future():
    rows=[row(f"2026-01-{i:02}") for i in range(1,26)]
    a=calibration(rows,"2026-02-01")
    assert a==calibration(rows+[row("2026-03-01")],"2026-02-01")
    assert a["markets"]["1X2"]["matches"]==5
    assert a["markets"]["CORNERS_OVER_9.5"]["matches"]==5

def test_no_bridge_invention():
    assert bridge([row("2026-01-01"),row("2026-01-02","uefa.cl")],"2026-02-01")["global_elo_available"] is False
    assert total_over(0,0)==0
