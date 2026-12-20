from datetime import datetime, timedelta, timezone
from uuid import NAMESPACE_URL, uuid5
import pytest
from app.analysis.h2h import h2h_history
from app.archive.versioned_archive import Archive, PREFIX, digest, encode, fingerprint, scope

NOW = datetime(2026, 12, 12, tzinfo=timezone.utc)


def game(i):
    return dict(provider_match_id=str(i), home_provider_team_id=12, away_provider_team_id=44,
                home_team="City", away_team="Barcelona", home_score=3, away_score=0,
                kickoff_utc=NOW-timedelta(days=i), observed_at=NOW-timedelta(hours=1),
                technical_observed_at=NOW+timedelta(hours=1), referee="Later",
                home_corners=0, away_corners=1, status="FINISHED")


def history(rows, **kw):
    return h2h_history("A", "B", 12, 44, rows, as_of=NOW, **kw)


@pytest.mark.parametrize("window", [5,10,20])
def test_scope(window):
    rows = [game(i) for i in range(25)]
    rows += [game(1), dict(game(31), home_provider_team_id=99),
             dict(game(32), observed_at=NOW+timedelta(seconds=1))]
    uid = str(uuid5(NAMESPACE_URL, "ma-analiz/bzzoiro/match/2"))
    r = history(rows, window=window, exclude_match_id=uid)
    assert r["total_h2h"] == 23
    assert len(r["matches"]) == r["windows"][str(window)]["played"] == window
    assert all(m["referee"] is None and m["corners"] is None for m in r["matches"])
    assert r["windows"]["all"]["over_15"] == 23


def test_zero_is_observed():
    r = history([dict(game(1), technical_observed_at=NOW)])
    assert r["matches"][0]["corners"]["home"] == 0
    assert r["windows"]["all"]["corners"]["samples"] == 1


def test_pinned_archive():
    h = digest(b"expected")
    part = dict(league="uefa.cl", season="2026-2027", rows=1, index=[["1","2025-01-01"]], bytes=8, license="bzzoiro",
                sha256=h, key=PREFIX+h+".parquet", teams=[12,44])
    raw = encode(dict(schema="bzzoiro/v72", rows=1, license="bzzoiro", parts=[part],
                      fingerprint=fingerprint([part])))
    with pytest.raises(ValueError):
        Archive(lambda k:raw+b"x",digest(raw))
    store = {PREFIX+digest(raw)+".json":raw}
    a = Archive(store.__getitem__,digest(raw))
    assert list(a.history(1,2)) == []
    with pytest.raises(KeyError):
        list(a.history(12,44))
    store[part["key"]] = b"tampered"
    with pytest.raises(ValueError):
        list(a.history(12,44))
    # Account-holder approval (2026-12-20, issue #201): tr.1 2026-2027 is in
    # Bzzoiro archive scope under licence v4.0; 2027-2028 stays unmapped.
    assert scope("tr.1","2026-2027") == ("11","1539")
    with pytest.raises(ValueError):
        scope("tr.1","2027-2028")
