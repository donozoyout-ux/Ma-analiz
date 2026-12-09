import json
from app.jobs.v6_r2_preflight import compare,license_status,ReadOnly
from app.storage.r2 import InMemoryObjectStore
from app.jobs.v516_readiness import archive_key
def row():
    return {"league":"en.pl","season":"2026-2027","date":"2026-09-01","home_team":"A","away_team":"B","home_identity":json.dumps(["name","a"]),"away_identity":json.dumps(["name","b"]),"home_score":2,"away_score":0,"sources":["openfootball"],"receipts":["test"],"promotion":"NO_GO","independent_final_verified":False,"regulation_verified":False}
def test_compare():
    r=row();k=archive_key(r)
    assert compare([r],[])["counts"]=={"NET_NEW_CANDIDATE":1}
    assert compare([r],[(k,{"score":(2,0)},None,r)])["counts"]=={"EXISTING_NO_NEW_FIELDS":1}
    assert compare([r],[(k,{"score":(1,0)},None,r)])["counts"]=={"VALUE_CONFLICT":1}
def test_lineage_and_read_only():
    r=row();r["sources"].append("r2:matches")
    assert license_status(r)=="SOURCE_LINEAGE_REVIEW"
    assert not hasattr(ReadOnly(InMemoryObjectStore()),"put_object")
