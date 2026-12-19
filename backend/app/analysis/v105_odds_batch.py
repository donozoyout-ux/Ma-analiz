"""V10.5 batch odds collection over licensed sources only.

Guarantees:
- Only reviewed licensed providers may be injected (catalog gate). No scraping,
  no robots-gated endpoints, no unverified integrations.
- Bounded TTL cache: cache hits never consume provider quota.
- Daily request budget with UTC rollover; exhaustion fails closed and stops
  further transport, mirroring app.api.prematch_odds.DisplayOdds discipline.
- Missing prices stay null. Markets the licensed feed does not cover produce
  no rows at all (never fabricated quotes).
- No HTTP client lives here: the caller injects a fetcher (production wires the
  reviewed Bzzoiro token client; tests inject fakes). This module performs no
  network I/O of its own.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from time import monotonic

from app.analysis.v105_market_catalog import LICENSED_ODDS_PROVIDERS, OddsQuote, normalize_quote

DEFAULT_DAILY_LIMIT = 240
DEFAULT_TTL = timedelta(minutes=30)
MAX_BATCH = 50
MAX_PROVIDERS_PER_MATCH = 8

#: Reviewed mapping from the licensed Bzzoiro flat odds payload to catalog
#: markets. Fields absent from the payload stay null; markets outside this
#: mapping are not quoted by the source and produce no rows.
BZZOIRO_FIELD_MAP = {
    "home_win": ("MATCH_RESULT", "1", None),
    "draw": ("MATCH_RESULT", "X", None),
    "away_win": ("MATCH_RESULT", "2", None),
    "over_15_goals": ("TOTAL_GOALS", "OVER", Decimal("1.5")),
    "under_15_goals": ("TOTAL_GOALS", "UNDER", Decimal("1.5")),
    "over_25_goals": ("TOTAL_GOALS", "OVER", Decimal("2.5")),
    "under_25_goals": ("TOTAL_GOALS", "UNDER", Decimal("2.5")),
    "over_35_goals": ("TOTAL_GOALS", "OVER", Decimal("3.5")),
    "under_35_goals": ("TOTAL_GOALS", "UNDER", Decimal("3.5")),
    "btts_yes": ("BTTS", "YES", None),
    "btts_no": ("BTTS", "NO", None),
}


class BatchQuotaExceeded(RuntimeError):
    code = "ODDS_BATCH_QUOTA_EXCEEDED"


def map_bzzoiro_payload(payload: dict, *, match_id: str, captured_at: datetime,
                        provider: str = "bzzoiro") -> list[OddsQuote]:
    """Normalize one licensed flat payload into catalog quotes.

    Unknown fields are ignored; null values are preserved as null odds;
    invalid non-null values fail closed with ODDS_VALUE_INVALID.
    """
    if provider not in LICENSED_ODDS_PROVIDERS:
        raise ValueError("ODDS_PROVIDER_NOT_LICENSED")
    raw = payload.get("odds")
    if not isinstance(raw, dict):
        raise ValueError("ODDS_SHAPE")
    quotes: list[OddsQuote] = []
    for field, (market_id, selection_id, line) in BZZOIRO_FIELD_MAP.items():
        if field not in raw:
            continue  # not quoted by the source: no row, never fabricated
        quotes.append(normalize_quote(match_id=match_id, market_id=market_id,
                                      selection_id=selection_id, provider=provider,
                                      captured_at=captured_at, odds=raw[field], line=line))
    return quotes


class LicensedOddsBatch:
    """Batch collector with TTL cache and a hard daily request budget."""

    def __init__(self, fetcher, *, provider: str = "bzzoiro",
                 daily_limit: int = DEFAULT_DAILY_LIMIT,
                 ttl: timedelta = DEFAULT_TTL, clock=monotonic):
        if provider not in LICENSED_ODDS_PROVIDERS:
            raise ValueError("ODDS_PROVIDER_NOT_LICENSED")
        if not callable(fetcher):
            raise ValueError("FETCHER_REQUIRED")
        if type(daily_limit) is not int or daily_limit <= 0:
            raise ValueError("DAILY_LIMIT_INVALID")
        if ttl <= timedelta(0):
            raise ValueError("TTL_INVALID")
        self._fetcher = fetcher
        self._provider = provider
        self._daily_limit = daily_limit
        self._ttl = ttl
        self._clock = clock
        self._cache: dict[str, tuple[float, list[OddsQuote]]] = {}
        self._day: str | None = None
        self._used = 0
        self._blocked = False

    # -- quota ---------------------------------------------------------------
    def _rollover(self, now: datetime) -> None:
        day = now.astimezone(timezone.utc).date().isoformat()
        if day != self._day:
            self._day, self._used, self._blocked = day, 0, False

    @property
    def used(self) -> int:
        return self._used

    @property
    def blocked(self) -> bool:
        return self._blocked

    # -- collection ----------------------------------------------------------
    def collect(self, match_ids: list[str], *, now: datetime) -> dict[str, list[OddsQuote]]:
        """Collect quotes for a batch. Cached matches bypass the provider."""
        if now.utcoffset() is None:
            raise ValueError("NOW_TIMEZONE_REQUIRED")
        if not isinstance(match_ids, list) or not match_ids:
            raise ValueError("MATCH_IDS_REQUIRED")
        if len(match_ids) > MAX_BATCH:
            raise ValueError("BATCH_SIZE_LIMIT")
        cleaned: list[str] = []
        for match_id in match_ids:
            if not isinstance(match_id, str) or not match_id.strip() or len(match_id) > 160:
                raise ValueError("MATCH_ID_INVALID")
            if match_id.strip() not in cleaned:
                cleaned.append(match_id.strip())
        self._rollover(now)
        out: dict[str, list[OddsQuote]] = {}
        misses: list[str] = []
        for match_id in cleaned:
            entry = self._cache.get(match_id)
            if entry and entry[0] > self._clock():
                out[match_id] = entry[1]
                continue
            if entry:
                del self._cache[match_id]
            misses.append(match_id)
        for match_id in misses:
            if self._blocked or self._used >= self._daily_limit:
                self._blocked = True
                break
            self._used += 1  # reserve before transport, like DisplayOdds
            try:
                payload = self._fetcher(match_id)
                quotes = map_bzzoiro_payload(payload, match_id=match_id,
                                             captured_at=now, provider=self._provider)
            except ValueError:
                quotes = []  # invalid payloads degrade to null, never crash the batch
            except Exception:
                self._blocked = True  # transport failures stop the whole batch
                quotes = []
            if not self._blocked:
                self._cache[match_id] = (self._clock() + self._ttl.total_seconds(), quotes)
                out[match_id] = quotes
        return out

    def stats(self) -> dict:
        return {"provider": self._provider, "day": self._day, "used": self._used,
                "limit": self._daily_limit, "blocked": self._blocked,
                "cached": len(self._cache)}
