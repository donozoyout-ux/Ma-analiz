"""Optional AI interpretation constrained to supplied deterministic evidence.

All AI providers are local (Ollama). No paid external API is used.
The AI only comments on verified statistics; it never invents odds, scores,
injuries, line-ups or referee information, and never changes the prediction
engine's probabilities.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Protocol

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from app.core.config import get_settings


_NUMBER_RE = re.compile(r"\d+(?:[.,]\d+)?")


class AIUnavailable(RuntimeError):
    pass


class CitedStatement(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str = Field(min_length=1, max_length=600)
    evidence_ids: list[str] = Field(min_length=1, max_length=10)


class LessonOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    classification: str = Field(pattern="^(OBSERVATION|PROPOSAL)$")
    statement: str = Field(min_length=1, max_length=1000)
    evidence_ids: list[str] = Field(min_length=1, max_length=20)


class MatchAIOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    summary: CitedStatement
    strengths: list[CitedStatement] = Field(default_factory=list, max_length=8)
    weaknesses: list[CitedStatement] = Field(default_factory=list, max_length=8)
    positive_signals: list[CitedStatement] = Field(default_factory=list, max_length=8)
    negative_signals: list[CitedStatement] = Field(default_factory=list, max_length=8)
    risks: list[CitedStatement] = Field(default_factory=list, max_length=8)
    conclusion: CitedStatement
    ai_confidence: float = Field(ge=0, le=1)


class AIProvider(Protocol):
    name: str

    def analyze_match(self, facts: dict[str, Any]) -> dict[str, Any]: ...
    def scan_patterns(self, patterns: list[dict[str, Any]]) -> dict[str, Any]: ...
    def summarize_analysis(self, facts: dict[str, Any]) -> dict[str, Any]: ...
    def generate_lesson(self, metrics: dict[str, Any]) -> dict[str, Any]: ...
    def daily_commentary(self, facts: dict[str, Any], schema: dict[str, Any]) -> dict[str, Any]: ...


@dataclass(frozen=True)
class AIAnalysis:
    status: str
    provider: str | None
    output: dict[str, Any] | None
    error: str | None = None


def _numbers(text: str) -> set[str]:
    return set(_NUMBER_RE.findall(text or ""))


def _validate_numeric_evidence(facts: dict[str, Any], citations: list[CitedStatement]) -> None:
    """Her AI cümlesinde geçen sayısal değer, cite edilen kaynak metinlerde
    mevcut olmalıdır. AI yeni bir sayı (skor, oran, olasılık, kart, korner
    vb.) uyduramaz."""
    evidence = facts.get("evidence", [])
    lookup = {str(item.get("id")): item for item in evidence if isinstance(item, dict)}
    for citation in citations:
        cited_numbers: set[str] = set()
        for fact_id in citation.evidence_ids:
            item = lookup.get(fact_id)
            if isinstance(item, dict):
                cited_numbers |= _numbers(str(item.get("text", "")))
        output_numbers = _numbers(citation.text)
        if output_numbers and not output_numbers.issubset(cited_numbers):
            stray = sorted(output_numbers - cited_numbers)
            raise ValueError(
                "AI output cites numeric values absent from cited evidence: "
                + ", ".join(stray))


def analyze_with_ai(provider: AIProvider | None, facts: dict[str, Any]) -> AIAnalysis:
    if provider is None:
        return AIAnalysis("AI_UNAVAILABLE", None, None, "AI provider is not configured")
    evidence = facts.get("evidence")
    if not isinstance(evidence, list) or not evidence or any(not isinstance(x, dict) or not x.get("id") for x in evidence):
        raise ValueError("AI input requires identified deterministic evidence rows")
    allowed = {str(item["id"]) for item in evidence}
    try:
        result = MatchAIOutput.model_validate(provider.analyze_match(facts))
        citations = [result.summary, result.conclusion]
        citations.extend(citation for group in (result.strengths, result.weaknesses, result.positive_signals,
                                                  result.negative_signals, result.risks) for citation in group)
        unknown = {fact_id for item in citations for fact_id in item.evidence_ids} - allowed
        if unknown:
            raise ValueError("AI output cites evidence IDs absent from its input")
        _validate_numeric_evidence(facts, citations)
    except (ValidationError, ValueError) as exc:
        return AIAnalysis("AI_INVALID_OUTPUT", provider.name, None, str(exc) or "AI output failed evidence validation")
    except Exception as exc:
        status = "AI_INVALID_OUTPUT" if "AI_INVALID_OUTPUT" in str(exc) else "AI_UNAVAILABLE"
        return AIAnalysis(status, provider.name, None, f"{status}: {type(exc).__name__}: {exc}")
    return AIAnalysis("AVAILABLE", provider.name, result.model_dump(), None)


def create_ai_provider(*, timeout_seconds: float = 30) -> AIProvider | None:
    """Return only explicitly configured providers; never put credentials in API output.

    Ollama is the default local provider. No paid external API key is required.
    """
    cfg = get_settings()
    if cfg.ollama_configured:
        from app.analysis.ollama import OllamaProvider
        return OllamaProvider(model=cfg.ollama_model_name,
                              base_url=cfg.ollama_base_url,
                              timeout_seconds=cfg.ollama_timeout_seconds)
    return None
