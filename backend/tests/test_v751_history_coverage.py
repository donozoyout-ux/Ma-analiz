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


def decode(doc, base=None):
    raw = json.dumps(doc).encode()
    return h.decode(raw, sha256(raw).hexdigest(), base or {("de.bl1", "2024-2025"):6339})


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
    with pytest.raises(ValueError):
        decode(fixture(), {("test.0","2000-2001"):6339})
    with pytest.raises(ValueError):
        h.decode(json.dumps(fixture()).encode(), "0"*64, {})


def test_missing_and_failed(monkeypatch):
    monkeypatch.delenv("MA_ANALIZ_V75_HISTORY_PIN", raising=False)
    assert h.coverage() == {"status":"NOT_CONFIGURED"}
    monkeypatch.setenv("MA_ANALIZ_V75_HISTORY_PIN", h.PIN)
    monkeypatch.setenv("MA_ANALIZ_V72_MANIFEST_SHA", h.BASE_PIN)
    def fail(*args):
        raise RuntimeError("private")
    monkeypatch.setattr(h,"cached",fail)
    assert h.coverage() == {"status":"ARCHIVE_UNAVAILABLE"}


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
