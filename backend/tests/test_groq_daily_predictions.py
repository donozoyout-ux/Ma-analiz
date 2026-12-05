from collections import Counter
from datetime import date, datetime, timedelta, timezone
import json
from math import exp
from random import Random
from types import SimpleNamespace

from fastapi.testclient import TestClient
import httpx
import pytest

from app.analysis import daily_prediction as model
from app.analysis.groq import GroqProvider, groq_health
from app.analysis.r2_match_analysis import ISTANBUL, cutoff_at
from app.api import daily_prediction as api
from app.core.config import Settings
from app.jobs.daily_prediction_worker import commentary, read_record, run
from app.jobs.european_league_r2 import BUCKET
from app.main import app
from app.storage.r2 import InMemoryObjectStore
from test_daily_analysis_worker import DAY, history

EVIDENCE = [{"id": "home_venue", "section": "home_advantages", "text": "Ev sahibi iç sahada puan kazandı."}]


def choices(evidence):
    return {"summary_id": evidence[0]["id"], "ranked_ids": [item["id"] for item in evidence]}


def groq_response(data):
    return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(data)}}]})


@pytest.mark.parametrize("variant, expected", [
    ("good", "AVAILABLE"), ("unknown_id", "AI_INVALID_OUTPUT"), ("bad_json", "AI_INVALID_OUTPUT"),
    ("wrong_section", "AI_INVALID_OUTPUT"), ("free_text", "AI_INVALID_OUTPUT"),
    (401, "HTTP_401"), (403, "HTTP_403"), (404, "MODEL_NOT_FOUND"), (429, "HTTP_429"),
    ("timeout", "TIMEOUT"), ("schema_error", "HTTP_400"), ("truncated", "COMPLETION_LENGTH"),
    ("empty_summary", "AI_INVALID_OUTPUT"), ("duplicate_rank", "AVAILABLE"),
])
def test_groq_evidence_schema_and_errors(variant, expected):
    def respond(request):
        payload = json.loads(request.content)
        assert request.url.path.endswith("/chat/completions")
        contract = payload["response_format"]["json_schema"]
        assert contract["strict"] and payload["reasoning_effort"] == "low"
        schema = contract["schema"]
        assert schema["additionalProperties"] is False
        assert set(schema["required"]) == set(schema["properties"])
        evidence_id = {"type": "string", "enum": ["home_venue"]}
        assert schema["properties"] == {"summary_id": evidence_id,
                                       "ranked_ids": {"type": "array", "items": evidence_id}}
        assert payload["max_completion_tokens"] == 1024
        result = choices(EVIDENCE)
        if variant == "timeout":
            raise httpx.ReadTimeout("sensitive upstream message", request=request)
        if isinstance(variant, int):
            return httpx.Response(variant, text="sensitive upstream message")
        if variant == "schema_error":
            return httpx.Response(400, json={"error": {"code": "invalid_json_schema", "message": "sensitive upstream message"}})
        if variant == "truncated":
            return httpx.Response(200, json={"choices": [{"finish_reason": "length"}],
                                             "usage": {"prompt_tokens": 12, "completion_tokens": 4, "total_tokens": 16}})
        if variant == "empty_summary":
            result["summary_id"] = ""
        if variant == "unknown_id":
            result["ranked_ids"] = ["unknown"]
        if variant == "wrong_section":
            result["away_advantages"] = ["home_venue"]
        if variant == "free_text":
            result["summary_id"] = "Uydurulmuş %99"
        if variant == "duplicate_rank":
            result["ranked_ids"] *= 2
        if variant == "bad_json":
            return httpx.Response(200, json={"choices": [{"message": {"content": "{oops"}}]})
        return groq_response(result)
    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        provider = GroqProvider(api_key="mock-secret", model="openai/gpt-oss-20b", client=client)
        result = commentary(provider, EVIDENCE)
    receipt = provider.last_request
    assert receipt["model"] == provider.model and receipt["latency_ms"] >= 0
    assert "mock-secret" not in str(receipt) and "sensitive upstream message" not in str(receipt)
    if variant == "schema_error":
        assert receipt["http_status"] == 400 and receipt["error_type"] == "invalid_json_schema"
    if variant == "truncated":
        assert receipt["http_status"] == 200 and receipt["usage"]["total_tokens"] == 16
    assert result.get("reason") == expected or result["status"] == expected
    assert "mock-secret" not in str(result) and "sensitive upstream message" not in str(result)
    if variant in {"good", "duplicate_rank"}:
        assert result["sections"]["summary"] == [{"evidence_id": "home_venue", "text": EVIDENCE[0]["text"]}]
        assert result["sections"]["home_advantages"] == result["sections"]["summary"]


def test_existing_health_probe_checks_requested_model_and_caches(monkeypatch):
    calls = []
    def list_models(url, **kwargs):
        calls.append(url)
        return httpx.Response(200, json={"data": [{"id": "openai/gpt-oss-20b"}]})
    monkeypatch.setattr(httpx, "get", list_models)
    cfg = Settings(_env_file=None, ai_provider="groq", groq_api_key="mock-key", groq_model="openai/gpt-oss-20b")
    assert groq_health(cfg) == groq_health(cfg) == ("CONNECTED", None)
    assert len(calls) == 1
    assert groq_health(cfg.model_copy(update={"groq_model": "unavailable"})) == ("UNAVAILABLE", "MODEL_NOT_FOUND")


def test_worker_groq_mock_archives_once_and_feed_uses_records(history, monkeypatch):
    source, fixture, _ = history
    output = InMemoryObjectStore()
    calls = []
    when = datetime.combine(DAY, datetime.min.time(), ISTANBUL) + timedelta(hours=23, minutes=55)
    def respond(request):
        calls.append(request)
        facts = json.loads(json.loads(request.content)["messages"][1]["content"])
        return groq_response(choices(facts["evidence"]))
    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        provider = GroqProvider(api_key="stub-key", model="openai/gpt-oss-20b", client=client)
        first = run(DAY, source, now=when, provider=provider, output=output, max_ai_calls=1)
        again = run(DAY, source, now=when, provider=provider, output=output)
        assert first["metrics"]["eligible"] == 1
        assert first["metrics"]["ai_comments"] == 1 and again["metrics"]["cached_records"] == 1
        assert len(calls) == len(output.list_objects("daily-predictions/")) == 1
        obj = output.list_objects("daily-predictions/")[0]
        assert len(output.list_objects("analysis-snapshots/")) == 1
        row, checksum = read_record(output, obj.key, obj.metadata["sha256"])
        assert row["match_id"] == fixture["id"] and row["forecast"]["mode"] == "STATISTICAL_ONLY"
        assert row["forecast"]["status"] == "MODEL_NOT_CALIBRATED" and row["forecast"]["probabilities"] == {}
        assert [row["statistics"][0]["windows"][str(n)]["matches"] for n in (5, 10, 20)] == [5, 10, 20]
        assert len(checksum) == 64 and row["published_at"] is None
        output.client = SimpleNamespace(close=lambda: None)
        monkeypatch.setattr(api, "open_read_store", lambda: output)
        scope = {"league": row["league"], "season": row["season"], "cutoff": row["cutoff"],
                 "match": {"id": row["match_id"], "date": row["day"], "home_team": row["home_team"],
                           "away_team": row["away_team"]}}
        assert api.archived_commentary(scope, when)["status"] == "AVAILABLE"
        assert api.archived_commentary({**scope, "season": "2025-2026"}, when) is None
        assert len(calls) == 1
        source.put_object(obj.key, output.get_object(obj.key), content_type="application/json", metadata=obj.metadata)
        assert run(DAY, source, now=when, provider=provider)["metrics"]["cached_records"] == 1
        monkeypatch.setattr(model, "VERSION", model.VERSION + "-next")
        revised = run(DAY, source, now=when, provider=provider, output=output)
        assert revised["metrics"]["ai_requests"] == 1 and len(output.list_objects("daily-predictions/")) == 2

    output.bucket = BUCKET
    output.client = SimpleNamespace(close=lambda: None)
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return when
    monkeypatch.setattr(api, "datetime", Clock)
    monkeypatch.setattr(api, "R2ObjectStore", lambda **_: output)
    monkeypatch.setattr(api, "publication_rows", lambda _: {})
    api._DAILY_FEED.clear()
    client = TestClient(app)
    try:
        first_feed = client.get("/api/v1/predictions/daily").json()
        assert first_feed["published"] == []
        assert first_feed["statistical"][0]["home_team"] == fixture["home_team"]
        assert first_feed["statistical"][0]["markets"] == {}
        warm = client.get("/api/v1/predictions/daily").json()
        assert warm["metrics"]["cached_records"] == 1 and warm["metrics"]["r2_requests"] == 0
    finally:
        api._DAILY_FEED.clear()
    output.put_object(obj.key, b"tampered", content_type="application/json", metadata=obj.metadata)
    with pytest.raises(ValueError, match="PREDICTION_RECEIPT_INVALID|PREDICTION_READBACK_FAILED"):
        read_record(output, obj.key, checksum)


def test_feed_empty_when_verified_daily_source_has_no_fixtures():
    now = datetime.combine(DAY, datetime.min.time(), ISTANBUL)
    feed = api.build_feed(InMemoryObjectStore(), DAY, now, {}, ai_configured=False)
    assert feed["published"] == feed["statistical"] == []
    assert feed["status"] == "NO_ELIGIBLE_FIXTURES" and not feed["ai_configured"]


def test_holdout_reliability_thresholds_and_prematch_observation(monkeypatch):
    rand = Random(144)
    start = date(2025, 7, 1)
    def draw(rate):
        value, n = rand.random(), 0
        probability = total = exp(-rate)
        while value >= total:
            n += 1
            probability *= rate / n
            total += probability
        return n

    rows = []
    for index in range(230):
        day = start + timedelta(days=index)
        for pair, means in enumerate(((2.5, 2.0), (.65, .65), (1.1, 1.3), (2.0, .65))):
            rows.append({"id": f"{index}-{pair}", "date": day.isoformat(), "home_team": f"H{pair}",
                         "away_team": f"A{pair}", "observed_at": cutoff_at(day) + timedelta(hours=23),
                         "regulation": [draw(value) for value in means]})
    available_history = Counter()
    real_fit = model.fit
    def fixed_fit(training, target):
        assert all(r["date"] < target["date"] and r["id"] != target["id"] for r in training)
        coverage, eligible = real_fit(training, target)
        available_history.update(r["date"] for r in training)
        rates = ((2.5, 2.0), (.65, .65), (1.1, 1.3), (2.0, .65))[int(target["home_team"][-1])]
        return coverage, rates if eligible is not None else None
    monkeypatch.setattr(model, "fit", fixed_fit)
    calibration = model.calibrate(rows)
    assert calibration["evaluated"] >= model.MIN_HOLDOUT
    assert any(report["passed"] for report in calibration["markets"].values())
    assert max(available_history) < calibration["holdout_start"]
    delayed = [{**row, "observed_at": datetime(2026, 7, 1, tzinfo=timezone.utc)} for row in rows]
    assert model.calibrate(delayed)["evaluated"] == 0
    target = {**rows[-1], "date": (start + timedelta(days=231)).isoformat(), "id": "new"}
    result = model.statistical_only(rows, target, cutoff_at(date.fromisoformat(target["date"])))
    assert result["probabilities"] and all(model.valid_market(m, p) for m, p in result["probabilities"].items())
