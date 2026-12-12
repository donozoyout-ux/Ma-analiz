"""Ollama kanıt doğrulama ve dayanıklılık testleri.

Uydurma veri, zaman aşımı, geçersiz JSON, eksik istatistik ve eş zamanlı
istek senaryolarını kapsar. AI yeni olasılık, skor, sakatlık, kadro veya
hakem bilgisi uyduramaz; tahmin motorunun olasılıklarını değiştiremez.
"""
from concurrent.futures import ThreadPoolExecutor, as_completed
import json

import httpx
import pytest

from app.analysis.ai import analyze_with_ai, AIAnalysis
from app.analysis.ollama import OllamaProvider, OllamaError


def _provider(client):
    return OllamaProvider(model="gemma4:12b", client=client)


def _facts(evidence):
    return {"evidence": evidence}


def test_numeric_fabrication_is_rejected():
    """AI cümlesinde kaynak metinde olmayan bir sayı geçerse çıkartılır."""
    evidence = [{"id": "e1", "section": "home_advantages",
                 "text": "Galatasaray son 5 maçta 3 galibiyet ve 1 beraberlik aldı."}]

    def respond(request):
        payload = json.loads(request.content)
        return httpx.Response(200, json={"response": json.dumps({
            "summary": {"text": "Galatasaray son 5 maçta 7 galibiyetle önde.", "evidence_ids": ["e1"]},
            "conclusion": {"text": "Form iyi.", "evidence_ids": ["e1"]},
            "strengths": [], "weaknesses": [], "positive_signals": [], "negative_signals": [],
            "risks": [], "ai_confidence": .6
        }), "done": True}, request=request)

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        result = analyze_with_ai(_provider(client), _facts(evidence))
    assert result.status == "AI_INVALID_OUTPUT"
    assert "absent from cited evidence" in (result.error or "")


def test_text_without_new_numbers_is_accepted():
    """Aynı sayıları tekrar eden metin geçerlidir."""
    evidence = [{"id": "e1", "section": "home_advantages",
                 "text": "Galatasaray son 5 maçta 3 galibiyet ve 1 beraberlik aldı."}]

    def respond(request):
        payload = json.loads(request.content)
        return httpx.Response(200, json={"response": json.dumps({
            "summary": {"text": "Galatasaray son 5 maçta 3 galibiyetle iyi forma sahip.", "evidence_ids": ["e1"]},
            "conclusion": {"text": "1 gol farkla bitiş bekleniyor.", "evidence_ids": ["e1"]},
            "strengths": [], "weaknesses": [], "positive_signals": [], "negative_signals": [],
            "risks": [], "ai_confidence": .5
        }), "done": True}, request=request)

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        result = analyze_with_ai(_provider(client), _facts(evidence))
    assert result.status == "AVAILABLE"
    assert result.output["summary"]["text"].endswith("iyi forma sahip.")


def test_invalid_json_is_rejected():
    """Ollama geçersiz JSON dönerse AI_INVALID_OUTPUT döner."""
    evidence = [{"id": "e1", "section": "home_advantages", "text": "Galatasaray 3 galibiyet aldı."}]

    def respond(request):
        return httpx.Response(200, json={"response": "{oops", "done": True}, request=request)

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        result = analyze_with_ai(_provider(client), _facts(evidence))
    assert result.status == "AI_INVALID_OUTPUT"


def test_timeout_is_unavailable():
    """Ollama zaman aşımına uğrarsa sistem AI_UNAVAILABLE döner ve devam eder."""

    def respond(request):
        raise httpx.TimeoutException("upstream timeout", request=request)

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        result = analyze_with_ai(_provider(client), _facts([
            {"id": "e1", "section": "home_advantages", "text": "Galatasaray 3 galibiyet aldı."}]))
    assert result.status == "AI_UNAVAILABLE"
    assert result.provider == "ollama"


def test_missing_evidence_is_unavailable():
    """Evidence listesi yoksa AI çalıştırılmaz."""
    provider = _provider(httpx.Client())
    with pytest.raises(ValueError, match="deterministic evidence rows"):
        analyze_with_ai(provider, {"evidence": []})


def test_unknown_evidence_id_is_rejected():
    """AI cite ettiği kimlik girdide yoksa çıkartılır."""
    evidence = [{"id": "e1", "section": "home_advantages", "text": "Galatasaray 3 galibiyet aldı."}]

    def respond(request):
        payload = json.loads(request.content)
        return httpx.Response(200, json={"response": json.dumps({
            "summary": {"text": "Form iyi.", "evidence_ids": ["e9"]},
            "conclusion": {"text": "Sonuç belirsiz.", "evidence_ids": ["e1"]},
            "strengths": [], "weaknesses": [], "positive_signals": [], "negative_signals": [],
            "risks": [], "ai_confidence": .4
        }), "done": True}, request=request)

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        result = analyze_with_ai(_provider(client), _facts(evidence))
    assert result.status == "AI_INVALID_OUTPUT"


def test_concurrent_analysis_requests():
    """Aynı anda gelen birden fazla Ollama isteği ayrı ayrı işlenir."""
    evidence = [{"id": "e1", "section": "home_advantages", "text": "Galatasaray 3 galibiyet aldı."}]

    def make_response(text):
        def respond(request):
            return httpx.Response(200, json={"response": json.dumps({
                "summary": {"text": text, "evidence_ids": ["e1"]},
                "conclusion": {"text": "Değerlendirme.", "evidence_ids": ["e1"]},
                "strengths": [], "weaknesses": [], "positive_signals": [], "negative_signals": [],
                "risks": [], "ai_confidence": .5
            }), "done": True}, request=request)
        return respond

    turkce = ["sıfır", "bir", "iki", "üç", "dört", "beş", "altı", "yedi"]
    results = []
    with ThreadPoolExecutor(max_workers=4) as executor:
        futures = []
        for index in range(8):
            client = httpx.Client(transport=httpx.MockTransport(make_response(f"Yorum {turkce[index]}")))
            futures.append(executor.submit(analyze_with_ai, _provider(client), _facts(evidence)))
        for future in as_completed(futures):
            results.append(future.result())

    assert len(results) == 8
    assert all(r.status == "AVAILABLE" for r in results)
    assert {r.output["summary"]["text"] for r in results} == {f"Yorum {t}" for t in turkce}
