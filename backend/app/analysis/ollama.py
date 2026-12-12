"""Ollama yerel AI sağlayıcısı; çıktı yalnızca verilen kanıta dayanır.

Ücretli bir dış API kullanılmaz. Sunucu http://localhost:11434 üzerinden
yerelde çalışır. Yapılandırılmayansa / bağlantı sağlanamazsa AI_UNAVAILABLE
döner ve sistem istatistiksel analizleriyle devam eder.
"""
from __future__ import annotations

from hashlib import sha256
import json
import threading
from time import monotonic
from typing import Any

import httpx
from pydantic import BaseModel, ConfigDict, Field

from app.analysis.ai import LessonOutput, MatchAIOutput


class OllamaError(RuntimeError):
    pass


def provider_error(status):
    return {401: "HTTP_401", 403: "HTTP_403", 404: "MODEL_NOT_FOUND", 429: "HTTP_429"}.get(
        status, "HTTP_5XX" if status >= 500 else "HTTP_ERROR")


_health_lock = threading.Lock()
_health_state = None


def ollama_health(settings):
    """Ollama sunucusunu ve yapılandırılmış modeli kontrol et.

    Returns ("CONNECTED", None) | ("UNAVAILABLE", reason) | ("NOT_CONFIGURED", None).
    """
    global _health_state
    base_url = (getattr(settings, "ollama_base_url", None) or "http://localhost:11434").rstrip("/")
    model = getattr(settings, "ollama_model_name", "gemma4:12b")
    scope = (base_url, model, sha256(model.encode()).digest())
    with _health_lock:
        if _health_state and _health_state[0] == scope and monotonic() < _health_state[1]:
            return _health_state[2]
        try:
            response = httpx.get(f"{base_url}/api/tags", timeout=5)
            if response.is_success:
                models = response.json().get("models", [])
                result = (("CONNECTED", None) if any(item.get("name") == model for item in models)
                          else ("UNAVAILABLE", "MODEL_NOT_FOUND"))
            else:
                result = "UNAVAILABLE", provider_error(response.status_code)
        except httpx.TimeoutException:
            result = "UNAVAILABLE", "TIMEOUT"
        except httpx.HTTPError:
            result = "UNAVAILABLE", "NETWORK"
        except (TypeError, ValueError, KeyError):
            result = "UNAVAILABLE", "INVALID_RESPONSE"
        _health_state = scope, monotonic() + 60, result
        return result


class EvidenceSelection(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    summary: list[str] = Field(min_length=1, max_length=2)
    home_advantages: list[str] = Field(max_length=3)
    away_advantages: list[str] = Field(max_length=3)
    goals: list[str] = Field(max_length=3)
    risks: list[str] = Field(max_length=3)
    evidence: list[str] = Field(max_length=4)
    warnings: list[str] = Field(max_length=3)


class OllamaProvider:
    name = "ollama"

    def __init__(self, *, model: str, base_url: str = "http://localhost:11434",
                 timeout_seconds: float = 30, client: httpx.Client | None = None):
        if not model.strip() or timeout_seconds <= 0:
            raise ValueError("Ollama model and positive timeout are required")
        self.model = model.strip()
        self.base_url = base_url.rstrip("/")
        self._client = client or httpx.Client(timeout=timeout_seconds)
        self._owns_client = client is None

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def _generate(self, instruction: str, data: dict[str, Any], *,
                  num_predict: int | None = None) -> dict[str, Any]:
        request = {
            "model": self.model,
            "prompt": instruction + "\n\n" + json.dumps(data, ensure_ascii=False, default=str),
            "stream": False,
        }
        if num_predict is not None:
            request["num_predict"] = num_predict
        try:
            response = self._client.post(f"{self.base_url}/api/generate", json=request)
        except httpx.TimeoutException:
            raise OllamaError("TIMEOUT") from None
        except httpx.HTTPError:
            raise OllamaError("NETWORK") from None
        if not response.is_success:
            code = provider_error(response.status_code)
            raise OllamaError(code)
        try:
            envelope = response.json()
            content = envelope.get("response", "")
            result = json.loads(content)
        except (ValueError, KeyError, IndexError, TypeError):
            raise RuntimeError("AI_INVALID_OUTPUT: Ollama response envelope was invalid") from None
        if not isinstance(result, dict):
            raise RuntimeError("AI_INVALID_OUTPUT: Ollama response was not a JSON object")
        return result

    def analyze_match(self, facts: dict[str, Any]) -> dict[str, Any]:
        output = self._generate(
            "Interpret only supplied evidence. Do not invent statistics, odds, samples, or conclusions. "
            "Return JSON with summary and conclusion as {text,evidence_ids}; strengths, weaknesses, "
            "positive_signals, negative_signals, risks as arrays of {text,evidence_ids}; ai_confidence 0..1. "
            "Every statement must cite IDs present in the input. Never recommend a bet as certain.", facts,
            num_predict=512)
        return MatchAIOutput.model_validate(output).model_dump()

    def summarize_analysis(self, facts: dict[str, Any]) -> dict[str, Any]:
        return self.analyze_match(facts)

    def scan_patterns(self, patterns: list[dict[str, Any]]) -> dict[str, Any]:
        evidence_ids = {str(item.get("id")) for item in patterns if item.get("id") is not None}
        result = self._generate(
            "Summarize only the supplied deterministic patterns. Do not change metrics or add patterns. "
            "Return JSON {patterns:[{pattern_id,description,evidence_ids}]}; cite only supplied pattern IDs.",
            {"patterns": patterns}, num_predict=512)
        rows = result.get("patterns")
        if not isinstance(rows, list):
            raise RuntimeError("AI_INVALID_OUTPUT: pattern scan schema is invalid")
        for row in rows:
            if not isinstance(row, dict) or str(row.get("pattern_id")) not in evidence_ids:
                raise RuntimeError("AI_INVALID_OUTPUT: pattern scan referenced an unknown pattern")
            if not set(row.get("evidence_ids") or []).issubset(evidence_ids):
                raise RuntimeError("AI_INVALID_OUTPUT: pattern scan cited unknown evidence")
        return {"patterns": rows}

    def generate_lesson(self, metrics: dict[str, Any]) -> dict[str, Any]:
        allowed = {str(item["id"]) for item in metrics.get("evidence", []) if isinstance(item, dict) and item.get("id")}
        result = LessonOutput.model_validate(self._generate(
            "Summarize supplied performance measurements only. Classify as OBSERVATION or PROPOSAL. "
            "Do not recommend a production strategy change. Cite supplied evidence IDs.", metrics,
            num_predict=512))
        if not set(result.evidence_ids).issubset(allowed):
            raise RuntimeError("AI_INVALID_OUTPUT: lesson cited unknown evidence")
        return result.model_dump()

    def daily_commentary(self, facts: dict[str, Any], schema: dict[str, Any]) -> dict[str, Any]:
        output = self._generate(
            "Türkçe maç yorumunu oluşturmak için yalnız verilen kanıt kimliklerini seç ve önem sırasına koy. "
            "Her alan, aynı 'section' değerine sahip kanıt kimliklerinin listesidir. "
            "summary alanına herhangi bir bölümden en fazla iki kimlik seç. "
            "Her alanı döndür; yeni metin, sayı, oran, olasılık veya kimlik yazma.", facts,
            num_predict=1024)
        return EvidenceSelection.model_validate(output).model_dump()
