"""V10.5 virtual coupon engine: wallet, coupon building, verified settlement.

Pure domain logic. No SQL, no network, no R2, no real money: every amount is
a bounded virtual unit and every coupon is explicitly marked paper/virtual.
Settlement runs only against verified results (FINAL + regulation_verified);
everything else stays pending. Missing odds stay null and unpriced coupons
are never paid out from invented prices.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from uuid import uuid4

from app.analysis.v105_market_catalog import (
    LOST, PUSH, UNMEASURED, WON,
    assert_selectors_independent, grade_leg, normalize_quote,
)

QUANT = Decimal("0.0001")
MAX_WALLET_BALANCE = Decimal("1000000")
MAX_STAKE = Decimal("10000")
MAX_LEGS = 6
COUPON_KINDS = frozenset({"SAFE", "BALANCED", "VALUE"})

# Coupon lifecycle
OPEN = "OPEN"
PARTIALLY_SETTLED = "PARTIALLY_SETTLED"
SETTLED_WON = "SETTLED_WON"
SETTLED_LOST = "SETTLED_LOST"
SETTLED_PUSH = "SETTLED_PUSH"
UNPRICED = "UNPRICED"


class InsufficientVirtualBalance(ValueError):
    code = "INSUFFICIENT_VIRTUAL_BALANCE"


class Wallet:
    """Bounded virtual balance. Virtual units only; never real money."""

    def __init__(self, user_id: str, balance: Decimal = Decimal("0")):
        if not isinstance(user_id, str) or not user_id.strip():
            raise ValueError("USER_ID_REQUIRED")
        self.user_id = user_id.strip()
        self.balance = self._clean(balance)

    @staticmethod
    def _clean(amount) -> Decimal:
        if isinstance(amount, bool):
            raise ValueError("AMOUNT_INVALID")
        try:
            value = Decimal(str(amount))
        except Exception:
            raise ValueError("AMOUNT_INVALID") from None
        if not value.is_finite() or value != value.quantize(Decimal("0.01")):
            raise ValueError("AMOUNT_INVALID")
        return value

    def add(self, amount) -> Decimal:
        value = self._clean(amount)
        if value <= 0:
            raise ValueError("AMOUNT_MUST_BE_POSITIVE")
        if self.balance + value > MAX_WALLET_BALANCE:
            raise ValueError("VIRTUAL_BALANCE_CAP")
        self.balance += value
        return self.balance

    def debit(self, amount) -> None:
        value = self._clean(amount)
        if value <= 0:
            raise ValueError("AMOUNT_MUST_BE_POSITIVE")
        if value > self.balance:
            raise InsufficientVirtualBalance()
        self.balance -= value

    def credit(self, amount) -> None:
        value = self._clean(amount)
        if value < 0:
            raise ValueError("AMOUNT_MUST_NOT_BE_NEGATIVE")
        if self.balance + value > MAX_WALLET_BALANCE:
            raise ValueError("VIRTUAL_BALANCE_CAP")
        self.balance += value


@dataclass(frozen=True)
class CouponLeg:
    match_id: str
    market_id: str
    selection_id: str
    period: str
    line: Decimal | None
    provider: str
    odds: Decimal | None
    captured_at: datetime
    status: str = "PENDING"          # PENDING/WON/LOST/PUSH/UNMEASURED
    payout_factor: Decimal | None = None
    settled_at: datetime | None = None

    @property
    def priced(self) -> bool:
        return self.odds is not None

    def as_dict(self) -> dict:
        return {
            "match_id": self.match_id, "market_id": self.market_id,
            "selection_id": self.selection_id, "period": self.period,
            "line": str(self.line) if self.line is not None else None,
            "provider": self.provider,
            "odds": str(self.odds) if self.odds is not None else None,
            "captured_at": self.captured_at.isoformat(), "status": self.status,
            "payout_factor": str(self.payout_factor) if self.payout_factor is not None else None,
            "settled_at": self.settled_at.isoformat() if self.settled_at else None,
        }


@dataclass(frozen=True)
class VirtualCoupon:
    id: str
    user_id: str
    kind: str
    stake: Decimal
    total_odds: Decimal | None     # None when any leg lacks a licensed price
    legs: tuple[CouponLeg, ...]
    status: str = OPEN
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    expires_at: datetime | None = None
    settled_at: datetime | None = None
    payout: Decimal | None = None

    def as_dict(self) -> dict:
        return {
            "id": self.id, "user_id": self.user_id, "kind": self.kind,
            "stake": str(self.stake),
            "total_odds": str(self.total_odds) if self.total_odds is not None else None,
            "status": self.status, "created_at": self.created_at.isoformat(),
            "expires_at": self.expires_at.isoformat() if self.expires_at else None,
            "settled_at": self.settled_at.isoformat() if self.settled_at else None,
            "payout": str(self.payout) if self.payout is not None else None,
            "virtual": True, "real_money": False,
            "legs": [leg.as_dict() for leg in self.legs],
        }


def _require_aware(stamp: datetime, code: str) -> datetime:
    if not isinstance(stamp, datetime) or stamp.utcoffset() is None:
        raise ValueError(code)
    return stamp


def build_coupon(specs: list[dict], wallet: Wallet, *, kind: str, stake,
                 now: datetime, expires_in: timedelta | None = None,
                 coupon_id: str | None = None,
                 card_policy=None) -> VirtualCoupon:
    """Build and stake one virtual coupon from licensed quote specs.

    specs: list of dicts accepted by catalog.normalize_quote (match_id,
    market_id, selection_id, provider, captured_at, odds, line, status).
    """
    now = _require_aware(now, "NOW_TIMEZONE_REQUIRED")
    if kind not in COUPON_KINDS:
        raise ValueError("COUPON_KIND_INVALID")
    if not 1 <= len(specs) <= MAX_LEGS:
        raise ValueError("COUPON_LEG_COUNT")
    stake_value = wallet._clean(stake)
    if stake_value <= 0 or stake_value > MAX_STAKE:
        raise ValueError("STAKE_INVALID")

    legs: list[CouponLeg] = []
    pairs: list[tuple[str, str]] = []
    seen_matches: dict[str, int] = {}
    for spec in specs:
        quote = normalize_quote(**spec)
        if quote.status != "AVAILABLE":
            raise ValueError("QUOTE_NOT_AVAILABLE")
        if quote.captured_at > now:
            raise ValueError("QUOTE_IN_FUTURE")
        pairs.append((quote.match_id, quote.market_id))
        seen_matches[quote.match_id] = seen_matches.get(quote.match_id, 0) + 1
        legs.append(CouponLeg(quote.match_id, quote.market_id, quote.selection_id,
                              quote.period, quote.line, quote.provider, quote.odds,
                              quote.captured_at))
    assert_selectors_independent(tuple(pairs))

    # Debit only after every validation passes (fail-closed, no partial state).
    wallet.debit(stake_value)
    priced = all(leg.priced for leg in legs)
    total = None
    if priced:
        product = Decimal("1")
        for leg in legs:
            product *= leg.odds
        total = product.quantize(QUANT, rounding=ROUND_HALF_UP)
    return VirtualCoupon(
        id=coupon_id or str(uuid4()), user_id=wallet.user_id, kind=kind,
        stake=stake_value, total_odds=total, legs=tuple(legs),
        expires_at=now + expires_in if expires_in else None,
    )


def _payout_factor(leg: CouponLeg, outcome: str) -> Decimal | None:
    if outcome == PUSH:
        return Decimal("1")
    if outcome == WON:
        return leg.odds  # may be None -> unpriced, coupon cannot pay
    return Decimal("0")


def settle_coupon(coupon: VirtualCoupon, results: dict[str, dict], *, now: datetime,
                  card_policy=None) -> VirtualCoupon:
    """Settle against verified results only. Unverified legs stay PENDING.

    results: match_id -> {"status": "FINAL", "regulation_verified": True, ...}.
    """
    now = _require_aware(now, "NOW_TIMEZONE_REQUIRED")
    if coupon.status not in (OPEN, PARTIALLY_SETTLED):
        raise ValueError("COUPON_NOT_SETTLABLE")
    legs: list[CouponLeg] = []
    for leg in coupon.legs:
        if leg.status in (WON, LOST, PUSH):
            legs.append(leg)
            continue
        result = results.get(leg.match_id)
        if result is None:
            legs.append(leg)  # stays PENDING; never guessed
            continue
        outcome = grade_leg(market_id=leg.market_id, selection_id=leg.selection_id,
                            line=leg.line, result=result, card_policy=card_policy)
        if outcome == UNMEASURED:
            legs.append(leg)
            continue
        legs.append(CouponLeg(leg.match_id, leg.market_id, leg.selection_id, leg.period,
                              leg.line, leg.provider, leg.odds, leg.captured_at,
                              outcome, _payout_factor(leg, outcome), now))
    statuses = {leg.status for leg in legs}
    if statuses == {PUSH}:
        status, payout = SETTLED_PUSH, coupon.stake  # full stake refund, no profit
    elif UNMEASURED in statuses or "PENDING" in statuses:
        status, payout = PARTIALLY_SETTLED, None
    elif LOST in statuses:
        status, payout = SETTLED_LOST, Decimal("0")
    else:  # all WON / PUSH mix
        factors = [leg.payout_factor for leg in legs]
        if any(f is None for f in factors):
            status, payout = UNPRICED, None  # won but unpriced: never invent a payout
        else:
            product = Decimal("1")
            for factor in factors:
                product *= factor
            total = product.quantize(QUANT, rounding=ROUND_HALF_UP)
            status, payout = SETTLED_WON, (coupon.stake * total).quantize(Decimal("0.01"))
    return VirtualCoupon(coupon.id, coupon.user_id, coupon.kind, coupon.stake,
                         coupon.total_odds, tuple(legs), status, coupon.created_at,
                         coupon.expires_at, now if status != PARTIALLY_SETTLED else None,
                         payout)


def apply_settlement(coupon: VirtualCoupon, wallet: Wallet) -> tuple[VirtualCoupon, Wallet]:
    """Credit a final settlement to the virtual wallet. Returns new coupon+wallet."""
    if coupon.status == SETTLED_WON:
        wallet.credit(coupon.payout)
    elif coupon.status == SETTLED_PUSH:
        wallet.credit(coupon.stake)
    elif coupon.status == SETTLED_LOST:
        pass  # stake already debited at build time
    else:
        raise ValueError("COUPON_NOT_FINAL")
    return coupon, wallet


def coupon_history(coupons: list[VirtualCoupon]) -> list[dict]:
    """Read-only history projection; newest first; no provider payloads."""
    ordered = sorted(coupons, key=lambda c: c.created_at, reverse=True)
    return [{
        "id": c.id, "kind": c.kind, "status": c.status,
        "stake": str(c.stake),
        "total_odds": str(c.total_odds) if c.total_odds is not None else None,
        "payout": str(c.payout) if c.payout is not None else None,
        "legs": len(c.legs),
        "created_at": c.created_at.isoformat(),
        "settled_at": c.settled_at.isoformat() if c.settled_at else None,
        "virtual": True, "real_money": False,
    } for c in ordered]


def performance(coupons: list[VirtualCoupon], *, now: datetime, days: int = 30) -> dict:
    """Aggregated virtual performance. Explicitly not publishable production
    performance and never a claim about real-money viability."""
    now = _require_aware(now, "NOW_TIMEZONE_REQUIRED")
    if days not in (7, 30, 90):
        raise ValueError("PERFORMANCE_WINDOW")
    start = now - timedelta(days=days)
    counts = {"coupons": 0, "settled": 0, "won": 0, "lost": 0, "push": 0,
              "pending": 0, "unpriced": 0, "partially_settled": 0,
              "evaluated_legs": 0, "won_legs": 0}
    stake_total = Decimal("0")
    payout_total = Decimal("0")
    odds_sum = Decimal("0")
    odds_count = 0
    for coupon in coupons:
        if not start <= coupon.created_at <= now:
            continue
        counts["coupons"] += 1
        stake_total += coupon.stake
        if coupon.total_odds is not None:
            odds_sum += coupon.total_odds
            odds_count += 1
        if coupon.status == SETTLED_WON:
            counts["settled"] += 1
            counts["won"] += 1
            payout_total += coupon.payout
        elif coupon.status == SETTLED_LOST:
            counts["settled"] += 1
            counts["lost"] += 1
        elif coupon.status == SETTLED_PUSH:
            counts["settled"] += 1
            counts["push"] += 1
            payout_total += coupon.stake
        elif coupon.status == UNPRICED:
            counts["unpriced"] += 1
        elif coupon.status == PARTIALLY_SETTLED:
            counts["partially_settled"] += 1
        else:
            counts["pending"] += 1
        for leg in coupon.legs:
            if leg.status in (WON, LOST, PUSH):
                counts["evaluated_legs"] += 1
                counts["won_legs"] += leg.status == WON
    settled = counts["won"] + counts["lost"]
    hit_rate = round(counts["won"] / settled, 4) if settled else None
    leg_hit = round(counts["won_legs"] / counts["evaluated_legs"], 4) if counts["evaluated_legs"] else None
    roi = None
    if stake_total > 0 and counts["settled"]:
        roi = float(((payout_total - stake_total) / stake_total).quantize(Decimal("0.0001")))
    return {**counts, "days": days, "hit_rate": hit_rate, "leg_hit_rate": leg_hit,
            "roi": roi, "stake_total": str(stake_total.quantize(Decimal("0.01"))),
            "payout_total": str(payout_total.quantize(Decimal("0.01"))),
            "avg_total_odds": str((odds_sum / odds_count).quantize(QUANT)) if odds_count else None,
            "publishable": False, "virtual": True, "real_money": False}
