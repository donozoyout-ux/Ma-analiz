import json
from hashlib import sha256

import pytest
from fastapi.testclient import TestClient

from app.api import v751_history_coverage as h
from app.main import app


def fixture():
    parts = []
    for i in range(177):
        league, season, pin = f"test.{i}", "2000-2001", f"{i:064x}"
        parts.append(dict(league=league, season=season, sha256=pin,
                          key=f"v75/history/{league}/{season}/{pin}.parquet",
                          rows=380 if i<176 else 360, bytes=100))
    return dict(schema="v75/history/1", base_plan=h.BASE_PLAN, parts=parts,
                coverage=dict(base=6339, score_only=67240, combined=73579, technical=5291),
                training=False, publishable=False)


def decode(doc, base=None, expected=6339):
    raw = json.dumps(doc).encode()
    return h.decode(raw, sha256(raw).hexdigest(), base if base is not None else {("de.bl1", "2024-2025"):6339}, expected)


def test_coverage():
    result = decode(fixture())
    rows = result.pop("league_seasons")
    assert result == dict(status="MANIFEST_VERIFIED", base_matches=6339,
        additional_score_matches=67240, total_matches=73579, full_technical_matches=5291,
        training=False, publishable=False)
    assert len(rows) == 178
    assert len({(r["league"],r["season"]) for r in rows}) == len(rows)
    assert sum(r["matches"] for r in rows if r["source"] == "score_only") == 67240
    assert sum(r["matches"] for r in rows if r["source"] == "base") == 6339
    assert all(set(r) == {"league","season","matches","source"} for r in rows)


@pytest.mark.parametrize("mutate", [
    lambda m: m.update(training=True),
    lambda m: m.update(publishable=True),
    lambda m: m.update(base_plan="bad"),
    lambda m: m["coverage"].update(combined=73580),
    lambda m: m["coverage"].update(technical=73579),
    lambda m: m["parts"].append(m["parts"][0]),
    lambda m: m["parts"][0].update(key="foreign"),
    lambda m: m["parts"][0].update(rows=True),
])
def test_invalid(mutate):
    m = fixture()
    mutate(m)
    with pytest.raises(ValueError):
        decode(m)


def test_overlap_and_bad_hash():
    # V10.9: a (league, season) present in BOTH the live base archive and the
    # frozen v75 score_only document is superseded by base (the historical
    # card/corner backfill case) - counted once as base, never double-listed,
    # and no longer a hard error.
    result = decode(fixture(), {("test.0", "2000-2001"): 6339})
    rows = result.pop("league_seasons")
    assert result["additional_score_matches"] == 67240 - 380   # test.0's 380 rows superseded
    assert result["total_matches"] == 6339 + 67240 - 380
    pairs = [(r["league"], r["season"]) for r in rows]
    assert len(pairs) == len(set(pairs))                        # no double-listing
    assert ("test.0", "2000-2001") in pairs
    assert sum(r["matches"] for r in rows if r["source"] == "base") == 6339
    # A bad manifest hash still fails closed.
    with pytest.raises(ValueError):
        h.decode(json.dumps(fixture()).encode(), "0"*64, {}, 6339)


def test_v108_pin_counts():
    # The V10.8 delta-append package carries 6,412 verified base rows while
    # the frozen v75 document keeps its historical coverage figures.
    result = decode(fixture(), {("de.bl1", "2024-2025"): 6412}, expected=6412)
    rows = result.pop("league_seasons")
    assert result == dict(status="MANIFEST_VERIFIED", base_matches=6412,
        additional_score_matches=67240, total_matches=73652, full_technical_matches=5291,
        training=False, publishable=False)
    assert sum(r["matches"] for r in rows if r["source"] == "base") == 6412
    # A count mismatch against the approved pin fails closed.
    with pytest.raises(ValueError):
        decode(fixture(), {("de.bl1", "2024-2025"): 6412}, expected=6339)
    with pytest.raises(ValueError):
        decode(fixture(), {("de.bl1", "2024-2025"): 6339}, expected=6412)
    assert h.is_approved_base_pin(h.BASE_PIN_V108) and h.is_approved_base_pin(h.BASE_PIN)
    assert h.is_approved_base_pin(h.BASE_PIN_V108_EXT)
    assert h.is_approved_base_pin(h.BASE_PIN_V108_TOPUP)
    assert h.is_approved_base_pin(h.BASE_PIN_V108_NIGHT)
    assert h.is_approved_base_pin(h.BASE_PIN_V108_DAY)
    assert h.is_approved_base_pin(h.BASE_PIN_V109_HIST)
    assert h.is_approved_base_pin(h.BASE_PIN_V109_HIST2)
    assert h.is_approved_base_pin(h.BASE_PIN_V109_HIST3)
    assert h.is_approved_base_pin(h.BASE_PIN_V109_HIST4)
    assert h.is_approved_base_pin(h.BASE_PIN_V110_B1)
    assert h.is_approved_base_pin(h.BASE_PIN_V110_B2)
    assert h.is_approved_base_pin(h.BASE_PIN_V110_B3)
    assert h.is_approved_base_pin(h.BASE_PIN_V110_B4)
    assert h.is_approved_base_pin(h.BASE_PIN_V110_B5)
    assert not h.is_approved_base_pin("0" * 64)
    assert h.BASE_COUNTS == {h.BASE_PIN: 6339, h.BASE_PIN_V108: 6412,
                             h.BASE_PIN_V108_EXT: 7907, h.BASE_PIN_V108_TOPUP: 7934,
                             h.BASE_PIN_V108_NIGHT: 7938, h.BASE_PIN_V108_DAY: 7949,
                             h.BASE_PIN_V109_HIST: 10249, h.BASE_PIN_V109_HIST2: 12549,
                             h.BASE_PIN_V109_HIST3: 14105, h.BASE_PIN_V109_HIST4: 14887,
                             h.BASE_PIN_V110_B1: 15849, h.BASE_PIN_V110_B2: 16845,
                             h.BASE_PIN_V110_B3: 17938, h.BASE_PIN_V110_B4: 18684,
                             h.BASE_PIN_V110_B5: 20277}
    # The expansion package decodes with its own approved count.
    result = decode(fixture(), {("de.bl1", "2024-2025"): 7907}, expected=7907)
    assert result["base_matches"] == 7907 and result["total_matches"] == 7907 + 67240


def test_missing_and_failed(monkeypatch):
    monkeypatch.delenv("MA_ANALIZ_V75_HISTORY_PIN", raising=False)
    assert h.coverage() == {"status":"NOT_CONFIGURED"}
    monkeypatch.setenv("MA_ANALIZ_V75_HISTORY_PIN", h.PIN)
    monkeypatch.setenv("MA_ANALIZ_V72_MANIFEST_SHA", "0"*64)
    assert h.coverage() == {"status":"NOT_CONFIGURED"}  # unapproved base pin fails closed
    monkeypatch.setenv("MA_ANALIZ_V72_MANIFEST_SHA", h.BASE_PIN)
    def fail(*args):
        raise RuntimeError("private")
    monkeypatch.setattr(h,"cached",fail)
    assert h.coverage() == {"status":"ARCHIVE_UNAVAILABLE"}


def test_v108_env_pin_is_configured(monkeypatch):
    monkeypatch.setenv("MA_ANALIZ_V75_HISTORY_PIN", h.PIN)
    monkeypatch.setenv("MA_ANALIZ_V72_MANIFEST_SHA", h.BASE_PIN_V108)
    calls = []
    monkeypatch.setattr(h, "cached", lambda *args: calls.append(args) or {"status": "MANIFEST_VERIFIED"})
    h.coverage()
    assert calls == [(h.PIN, h.BASE_PIN_V108, 6412)]
    assert h.live_base_pin() == h.BASE_PIN_V108
    monkeypatch.setenv("MA_ANALIZ_V72_MANIFEST_SHA", "0"*64)
    assert h.live_base_pin() == h.BASE_PIN


def test_public_boundary(monkeypatch):
    monkeypatch.setenv("MA_ANALIZ_R2_READ_ONLY","1")
    def coverage_with_private_fields():
        result = decode(fixture())
        result["raw_rows"] = ["private"]
        result["league_seasons"][0]["key"] = "private-object-key"
        return result
    monkeypatch.setattr(h,"coverage",coverage_with_private_fields)
    client = TestClient(app)
    path = "/api/v1/v751/history-coverage"
    assert client.get(path).json() == decode(fixture())
    assert client.get(path+"?league=de.bl1").status_code == 403
    assert client.post(path).status_code == 405
