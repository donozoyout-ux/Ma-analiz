from datetime import date
from copy import deepcopy
from uuid import uuid4
import pytest
from app.jobs.v78_fixture_only_candidate import SCOPE, build


def report():
    days=["2026-12-14","2026-12-15"]
    return dict(day=days[0],r2_writes=0,database_writes=0,training=False,provider_requests=35,
        leagues=[dict(league=k,provider_id=v[0],season_id=v[1],
            status="RESEARCH_ONLY_FIXTURES_OBSERVED",existing_fixture_scope=False,
            provider_fixture_query_attempted=True,dates=[
                dict(date=d,provider_count=0,bulletin_count=0,unmatched_provider_rows=[]) for d in days
            ]) for k,v in SCOPE.items()])


def test_fixture_only():
    a=report()
    target=a["leagues"][0]["dates"][0]
    target.update(provider_count=1,unmatched_provider_rows=[dict(id=str(uuid4()),
        date="2026-12-14",kickoff="2026-12-14T20:00:00+03:00",home="A",away="B",status="2nd_half")])
    result=build(a)
    row=result["days"]["2026-12-14"][0]
    assert row["status"]=="2ND_HALF" and row["score"] is None
    assert row["fixture_only"] and not row["analysis_available"] and not row["odds_available"]
    assert result["source_observed_at"] is None and not result["publishable"]
    assert len(result["coverage"])==16 and not result["calendar_complete"]


@pytest.mark.parametrize("change", ["season","missing","existing","count","training","scope"])
def test_reject_invalid_audit(change):
    a=report()
    row=a["leagues"][0]
    if change=="season": row["season_id"]="999"
    if change=="missing": a["leagues"].pop()
    if change=="existing": row["dates"][0]["bulletin_count"]=1
    if change=="count": row["dates"][0]["provider_count"]=1
    if change=="training": a["training"]=True
    if change=="scope": row["existing_fixture_scope"]=True
    with pytest.raises(ValueError):
        build(a)
