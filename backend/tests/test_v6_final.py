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


def test_explicit_translated_names():
    slots=[{"team":"FC Arsenal","competition":"uefa.cl"},{"team":"Benfica Lissabon","competition":"uefa.el"}]
    catalogs={"en.pl":[{"id":18,"name":"Arsenal FC"}],"pt.1":[{"id":37,"name":"SL Benfica"}]}
    result=job.identity_candidates(slots,catalogs)
    assert result[0]["provider_candidates"]==[("en.pl",18)]
    assert result[1]["provider_candidates"]==[("pt.1",37)]
    assert job.choose(result[0],{},True)==("en.pl",18)

def test_exact_cup_ambiguous_stays_blocked():
    s={"competition":"uefa.cl","team":"Other","provider_candidates":[("en.pl",1),("it.1",2)]}
    assert job.choose(s,{},True) is None


def test_retry_bounded_and_404():
    import pytest
    from app.providers.base import ProviderUnavailable,ProviderRateLimited
    calls=[];wait=[]
    def transient():
        calls.append(1)
        if len(calls)<3: raise ProviderUnavailable("timeout")
        return 42
    assert job.retry_unavailable(transient,sleep=wait.append)==42
    assert wait==[1,2]
    def missing(): raise ProviderUnavailable("HTTP 404")
    with pytest.raises(ProviderUnavailable):job.retry_unavailable(missing,sleep=lambda _:pytest.fail("404 retry"))
    def rate(): raise ProviderRateLimited()
    with pytest.raises(ProviderRateLimited):job.retry_unavailable(rate,sleep=lambda _:pytest.fail("rate retry"))

def test_new_candidate_and_date_guard():
    k=("en.pl","2026-2027","2026-11-01",("bzzoiro",18),("bzzoiro",13))
    sides=[("18","Arsenal"),("13","Chelsea")]
    row,reason=job.candidate_row(k,"42",(0,0),sides,"2026-12-09T10:00:00+00:00","a"*64,{},set())
    assert reason is None and row["home_score"]==0 and row["regulation_verified"] is False
    assert job.ready.archive_key(row)==k
    later=(*k[:2],"2026-11-02",*k[3:])
    assert job.candidate_row(later,"43",(0,0),sides,"2026-12-09T10:00:00+00:00","a"*64,{k:row},set())[0] is None
    assert job.candidate_row(k,"42",(0,0),sides,"2026-12-09T10:00:00+00:00","a"*64,{}, {k})[0] is None
