"""Groq Chat Completions adapter; output remains advisory and evidence-bound."""
from __future__ import annotations

from hashlib import sha256
import json
from threading import Lock
from time import monotonic
from typing import Any

import httpx
from pydantic import BaseModel, ConfigDict, Field

from app.analysis.ai import MatchAIOutput


class GroqError(RuntimeError):
    pass


SAFE_API_CODES = frozenset({
    "authentication_error", "insufficient_quota", "invalid_api_key", "invalid_request_error",
    "invalid_json_schema", "context_length_exceeded", "json_validate_failed",
    "model_decommissioned", "model_not_found", "rate_limit_exceeded",
    "server_error", "unsupported_value",
})


def provider_error(status):
    return {401: "HTTP_401", 403: "HTTP_403", 404: "MODEL_NOT_FOUND", 429: "HTTP_429"}.get(
        status, "HTTP_5XX" if status >= 500 else f"HTTP_{status}" if 400 <= status < 500 else "HTTP_ERROR")


_health_lock = Lock()
_health_state = None


def groq_health(settings):
    global _health_state
    if settings.groq_missing_env:
        return "NOT_CONFIGURED", None
    if settings.groq_invalid_env:
        return "ERROR", "INVALID_CONFIGURATION"
    key = (settings.groq_api_key or "").strip() or (settings.ai_api_key or "").strip()
    scope = (settings.groq_base_url, settings.groq_model, sha256(key.encode()).digest())
    with _health_lock:
        if _health_state and _health_state[0] == scope and monotonic() < _health_state[1]:
            return _health_state[2]
        try:
            response = httpx.get(f"{settings.groq_base_url.rstrip('/')}/models",
                                 headers={"Authorization": f"Bearer {key}"}, timeout=5)
            if response.is_success:
                models = response.json()["data"]
                result = (("CONNECTED", None) if any(item["id"] == settings.groq_model for item in models)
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


class LessonOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    classification: str = Field(pattern="^(OBSERVATION|PROPOSAL)$")
    statement: str = Field(min_length=1, max_length=1000)
    evidence_ids: list[str] = Field(min_length=1, max_length=20)


class GroqProvider:
    name = "groq"

    def __init__(self, *, api_key: str, model: str, base_url: str = "https://api.groq.com/openai/v1",
                 timeout_seconds: float = 30, client: httpx.Client | None = None):
        if not api_key.strip() or not model.strip() or timeout_seconds <= 0:
            raise ValueError("Groq API key, model, and positive timeout are required")
        self._api_key, self.model = api_key.strip(), model.strip()
        self.base_url = base_url.rstrip("/")
        self._client = client or httpx.Client(timeout=timeout_seconds)
        self._owns_client = client is None
        self.last_request: dict[str, Any] | None = None

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def _chat(self, instruction: str, data: dict[str, Any], *, response_format=None, max_tokens=None) -> dict[str, Any]:
        request = {"model": self.model, "temperature": 0.1, "response_format": {"type": "json_object"},
                   "messages": [{"role": "system", "content": instruction},
                                {"role": "user", "content": json.dumps(data, ensure_ascii=False, default=str)}]}
        if response_format is not None:
            request["response_format"] = response_format
        if max_tokens is not None:
            request["max_completion_tokens"] = max_tokens
        if self.model in {"openai/gpt-oss-20b", "openai/gpt-oss-120b"} and response_format is not None:
            request["reasoning_effort"] = "low"
        started = monotonic()
        receipt = {"model": self.model, "http_status": None, "error_type": None, "usage": None}
        self.last_request = receipt
        try:
            response = self._client.post(f"{self.base_url}/chat/completions", json=request,
                headers={"Authorization": f"Bearer {self._api_key}", "Content-Type": "application/json"})
        except httpx.TimeoutException:
            receipt["error_type"] = "TIMEOUT"
            raise GroqError("TIMEOUT") from None
        except httpx.HTTPError:
            receipt["error_type"] = "NETWORK"
            raise GroqError("NETWORK") from None
        finally:
            receipt["latency_ms"] = round((monotonic() - started) * 1000)
        receipt["http_status"] = response.status_code
        if not response.is_success:
            code = provider_error(response.status_code)
            receipt["error_type"] = code
            try:
                error = response.json()["error"]
                safe_codes = [error.get(field) for field in ("code", "type")]
                receipt["error_type"] = next((value for value in safe_codes
                                              if isinstance(value, str) and value in SAFE_API_CODES), code)
                if response.status_code == 400 and receipt["error_type"] in {"model_not_found", "model_decommissioned"}:
                    code = "MODEL_NOT_FOUND"
            except (ValueError, TypeError, KeyError, AttributeError):
                pass
            raise GroqError(code)
        try:
            envelope = response.json()
            usage = envelope.get("usage")
            if isinstance(usage, dict):
                receipt["usage"] = {key: usage[key] for key in ("prompt_tokens", "completion_tokens", "total_tokens")
                                    if type(usage.get(key)) is int and usage[key] >= 0} or None
            choice = envelope["choices"][0]
            if choice.get("finish_reason") == "length":
                receipt["error_type"] = "COMPLETION_LENGTH"
                raise GroqError("COMPLETION_LENGTH")
            content = choice["message"]["content"]
            result = json.loads(content)
        except (ValueError, KeyError, IndexError, TypeError, AttributeError):
            receipt["error_type"] = "AI_INVALID_OUTPUT"
            raise RuntimeError("AI_INVALID_OUTPUT: Groq response envelope was invalid") from None
        if not isinstance(result, dict):
            receipt["error_type"] = "AI_INVALID_OUTPUT"
            raise RuntimeError("AI_INVALID_OUTPUT: Groq response was not a JSON object")
        return result

    def daily_commentary(self, facts, schema):
        response_format = {"type": "json_schema", "json_schema": {
            "name": "daily_evidence_selection", "strict": True, "schema": schema,
        }} if self.model in {"openai/gpt-oss-20b", "openai/gpt-oss-120b"} else {"type": "json_object"}
        return self._chat(
            "Türkçe maç yorumu için verilen kanıtlardan bir özet kimliği seç ve diğer yararlı kimlikleri sırala. "
            "summary_id alanı bir kanıt kimliğidir, ranked_ids alanı önem sırasıyla kanıt kimliklerinin listesidir. "
            "İki alanı da döndür. Yalnız verilen kimlikleri kullan. Yeni metin, sayı veya olasılık yazma.",
            facts, response_format=response_format, max_tokens=1024)

    def analyze_match(self, facts: dict[str, Any]) -> dict[str, Any]:
        output = self._chat(
            "Interpret only supplied evidence. Do not invent statistics, odds, samples, or conclusions. "
            "Return JSON with summary and conclusion as {text,evidence_ids}; strengths, weaknesses, "
            "positive_signals, negative_signals, risks as arrays of {text,evidence_ids}; ai_confidence 0..1. "
            "Every statement must cite IDs present in the input. Never recommend a bet as certain.", facts)
        return MatchAIOutput.model_validate(output).model_dump()

    def summarize_analysis(self, facts: dict[str, Any]) -> dict[str, Any]:
        return self.analyze_match(facts)

    def scan_patterns(self, patterns: list[dict[str, Any]]) -> dict[str, Any]:
        evidence_ids = {str(item.get("id")) for item in patterns if item.get("id") is not None}
        result = self._chat(
            "Summarize only the supplied deterministic patterns. Do not change metrics or add patterns. "
            "Return JSON {patterns:[{pattern_id,description,evidence_ids}]}; cite only supplied pattern IDs.",
            {"patterns": patterns})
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
        result = LessonOutput.model_validate(self._chat(
            "Summarize supplied performance measurements only. Classify as OBSERVATION or PROPOSAL. "
            "Do not recommend a production strategy change. Cite supplied evidence IDs.", metrics))
        if not set(result.evidence_ids).issubset(allowed):
            raise RuntimeError("AI_INVALID_OUTPUT: lesson cited unknown evidence")
        return result.model_dump()
