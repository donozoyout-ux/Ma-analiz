from app.jobs import v6_final as job

def test_cup_requires_review():
    slots=[{"team":"Arsenal","competition":"uefa.cl"}]
    catalogs={"en.pl":[{"id":"18","name":"Arsenal FC"}]}
    s=job.identity_candidates(slots,catalogs)[0]
    assert s["provider_candidates"]==[("en.pl",18)]
    assert job.choose(s,{}) is None
    assert job.choose(s,{"Arsenal":{"league":"en.pl","provider_team_id":18}})==("en.pl",18)

def test_wrong_league_and_ambiguous():
    s={"team":"Other","competition":"en.pl"}
    c={"en.pl":[{"id":1,"name":"Other","league_id":3},{"id":2,"name":"Other"},{"id":3,"name":"Other"}]}
    out=job.identity_candidates([s],c)[0]
    assert len(out["provider_candidates"])==2
    assert job.choose(out,{}) is None

def test_exact_only():
    s={"team":"Unknown FC","competition":"uefa.cl"}
    out=job.identity_candidates([s],{"en.pl":[{"id":42,"name":"Unknown"}]})[0]
    assert out["provider_candidates"]==[]
