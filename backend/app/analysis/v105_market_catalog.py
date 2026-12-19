"""V10.5 market catalog: definitions, licensed quote normalization, settlement rules.

Pure domain logic only. No SQL, no network, no provider clients, no R2 access.

Policy:
- Only reviewed, licensed/permissioned odds sources may enter (see
  app.providers.source_policy). Bzzoiro is the only source with a reviewed
  token-based odds endpoint; goaloo odds are robots/AJAX blocked, football-data
  is prohibited for this product, openfootball/openligadb provide no odds.
  Scrapers and unverified integrations are rejected fail-closed.
- Missing odds and missing technical data stay null/UNMEASURED. Nothing is
  inferred, fabricated or back-filled from other markets.
- Card-point rules and card-count rules are defined and graded separately.
- Related selections are never treated as independent: duplicate dependency
  groups and declared correlations are rejected inside one coupon, and
  joint-probability estimation refuses to multiply correlated markets.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, InvalidOperation
from math import isfinite

# ---------------------------------------------------------------------------
# Source licensing gate
# ---------------------------------------------------------------------------
#: Providers with a reviewed licence/permission covering automated odds access.
#: Extend only after a written licence review like app/providers/source_policy.py.
LICENSED_ODDS_PROVIDERS = frozenset({"bzzoiro"})

PERIODS = frozenset({"FULL", "FIRST_HALF", "SECOND_HALF"})
QUOTE_STATUSES = frozenset({"AVAILABLE", "SUSPENDED", "CLOSED", "SETTLED"})

# ---------------------------------------------------------------------------
# Dependency groups and declared correlations
# ---------------------------------------------------------------------------
#: Markets sharing one underlying outcome. A coupon may hold at most one leg
#: per (match, group); their probabilities must never be multiplied as if
#: independent.
DEPENDENCY_GROUPS: dict[str, frozenset[str]] = {
    "FULL_RESULT": frozenset({"MATCH_RESULT", "DOUBLE_CHANCE", "DRAW_NO_BET"}),
    "TOTAL_GOALS": frozenset({"TOTAL_GOALS", "BTTS"}),
    "FIRST_HALF_RESULT": frozenset({"FIRST_HALF_RESULT"}),
    "SECOND_HALF_RESULT": frozenset({"SECOND_HALF_RESULT"}),
    "TOTAL_CORNERS": frozenset({"TOTAL_CORNERS", "FIRST_CORNER", "FIRST_HALF_TOTAL_CORNERS"}),
    "CARD_EVENTS": frozenset({"TOTAL_CARDS", "TOTAL_CARDS_POINTS", "TEAM_CARDS", "RED_CARDS"}),
}

#: Cross-group correlations that still must not be combined without a
#: provider-quoted combined market. Kept explicit and reviewable.
CORRELATED_GROUP_PAIRS = (
    frozenset({"FULL_RESULT", "TOTAL_GOALS"}),
    frozenset({"CARD_EVENTS", "TOTAL_CORNERS"}),
)


def dependency_group(market_id: str) -> str:
    for group, members in DEPENDENCY_GROUPS.items():
        if market_id in members:
            return group
    raise ValueError("MARKET_NOT_IN_CATALOG")


def markets_in_group(group: str) -> frozenset[str]:
    if group not in DEPENDENCY_GROUPS:
        raise ValueError("DEPENDENCY_GROUP_UNKNOWN")
    return DEPENDENCY_GROUPS[group]


# ---------------------------------------------------------------------------
# Market definitions
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class Market:
    market_id: str
    label_tr: str
    selections: tuple[str, ...]
    period: str
    line_required: bool
    lines: tuple[Decimal, ...]
    grade: str  # settlement rule identifier; each rule is graded separately


def _lines(*values: str) -> tuple[Decimal, ...]:
    return tuple(Decimal(v) for v in values)


_HALF_STEP = _lines("0.5", "1.5", "2.5", "3.5", "4.5", "5.5", "6.5", "7.5", "8.5", "9.5")
_CORNERS = _lines("7.5", "8.5", "9.5", "10.5", "11.5", "12.5", "13.5", "14.5", "15.5", "16.5", "17.5")
_CARDS = _lines("1.5", "2.5", "3.5", "4.5", "5.5", "6.5", "7.5", "8.5")
_RED_CARDS = _lines("0.5", "1.5", "2.5")

MARKETS: dict[str, Market] = {
    m.market_id: m for m in (
        Market("MATCH_RESULT", "Maç sonucu", ("1", "X", "2"), "FULL", False, (), "SCORE_1X2"),
        Market("DOUBLE_CHANCE", "Çifte şans", ("1X", "12", "X2"), "FULL", False, (), "SCORE_DOUBLE_CHANCE"),
        Market("DRAW_NO_BET", "Beraberlikte iade", ("1", "2"), "FULL", False, (), "SCORE_DRAW_NO_BET"),
        Market("TOTAL_GOALS", "Gol alt/üst", ("OVER", "UNDER"), "FULL", True, _HALF_STEP, "GOAL_LINE"),
        Market("BTTS", "Karşılıklı gol", ("YES", "NO"), "FULL", False, (), "BTTS"),
        Market("FIRST_HALF_RESULT", "İlk yarı sonucu", ("1", "X", "2"), "FIRST_HALF", False, (), "HT_SCORE_1X2"),
        Market("SECOND_HALF_RESULT", "İkinci yarı sonucu", ("1", "X", "2"), "SECOND_HALF", False, (), "SH_SCORE_1X2"),
        Market("TOTAL_CORNERS", "Korner alt/üst", ("OVER", "UNDER"), "FULL", True, _CORNERS, "CORNER_LINE"),
        Market("FIRST_CORNER", "İlk korner", ("HOME", "AWAY", "NONE"), "FULL", False, (), "FIRST_CORNER"),
        Market("FIRST_HALF_TOTAL_CORNERS", "İlk yarı korner alt/üst", ("OVER", "UNDER"), "FIRST_HALF", True, _CORNERS, "FIRST_HALF_CORNER_LINE"),
        Market("TOTAL_CARDS", "Kart alt/üst (adedi)", ("OVER", "UNDER"), "FULL", True, _CARDS, "CARD_COUNT_LINE"),
        Market("TOTAL_CARDS_POINTS", "Kart alt/üst (puan)", ("OVER", "UNDER"), "FULL", True, _CARDS, "CARD_POINTS_LINE"),
        Market("TEAM_CARDS", "Takım kartları (adedi)", ("HOME_OVER", "HOME_UNDER", "AWAY_OVER", "AWAY_UNDER"), "FULL", True, _CARDS, "TEAM_CARD_COUNT_LINE"),
        Market("RED_CARDS", "Kırmızı kart", ("OVER", "UNDER"), "FULL", True, _RED_CARDS, "RED_CARD_LINE"),
        Market("COMBINED", "Birleşik pazar", (), "FULL", False, (), "COMBINED"),
    )
}

#: COMBINED selection syntax: "MARKET_ID:SELECTION[@LINE];..." with two or more
#: parts. Parts needing a line must carry it ("TOTAL_GOALS:OVER@2.5"). Parts
#: must belong to different dependency groups; the combined leg is only valid
#: with a provider-quoted price or stays unpriced (null).
COMBINED_SEPARATOR = ";"
COMBINED_PART_SEPARATOR = ":"
COMBINED_LINE_SEPARATOR = "@"


def is_known_market(market_id: str) -> bool:
    return market_id in MARKETS


def market_lines(market_id: str) -> tuple[Decimal, ...]:
    market = MARKETS.get(market_id)
    if market is None:
        raise ValueError("MARKET_NOT_IN_CATALOG")
    return market.lines


def validate_combined_selection(selection: str) -> tuple[tuple[str, str, Decimal | None], ...]:
    """Parse and validate a combined selection into ((market, selection, line), ...)."""
    if not isinstance(selection, str) or not selection.strip():
        raise ValueError("COMBINED_SELECTION_REQUIRED")
    parts: list[tuple[str, str, Decimal | None]] = []
    groups: set[str] = set()
    for chunk in selection.split(COMBINED_SEPARATOR):
        chunk = chunk.strip()
        if COMBINED_PART_SEPARATOR not in chunk:
            raise ValueError("COMBINED_PART_MALFORMED")
        market_id, _, tail = chunk.partition(COMBINED_PART_SEPARATOR)
        market_id = market_id.strip()
        market = MARKETS.get(market_id)
        if market is None or market_id == "COMBINED":
            raise ValueError("COMBINED_PART_UNKNOWN")
        sel, _, line_text = tail.partition(COMBINED_LINE_SEPARATOR)
        sel = sel.strip()
        if sel not in market.selections:
            raise ValueError("COMBINED_PART_UNKNOWN")
        line: Decimal | None = None
        if line_text:
            try:
                line = Decimal(line_text)
            except (InvalidOperation, TypeError, ValueError):
                raise ValueError("LINE_INVALID") from None
            if not line.is_finite() or line not in market.lines:
                raise ValueError("LINE_NOT_IN_CATALOG")
        if market.line_required and line is None:
            raise ValueError("COMBINED_PART_LINE_REQUIRED")
        if not market.line_required and line is not None:
            raise ValueError("COMBINED_PART_LINE_NOT_ALLOWED")
        group = dependency_group(market_id)
        if group in groups:
            raise ValueError("COMBINED_PARTS_DEPENDENT")
        groups.add(group)
        parts.append((market_id, sel, line))
    if len(parts) < 2:
        raise ValueError("COMBINED_NEEDS_AT_LEAST_TWO_PARTS")
    return tuple(parts)


# ---------------------------------------------------------------------------
# Odds quotes
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class OddsQuote:
    """One licensed market observation. Missing odds stay None, never invented."""
    match_id: str
    market_id: str
    selection_id: str
    period: str
    line: Decimal | None
    provider: str
    odds: Decimal | None
    captured_at: datetime
    status: str

    def as_dict(self) -> dict:
        return {
            "match_id": self.match_id,
            "market_id": self.market_id,
            "selection_id": self.selection_id,
            "period": self.period,
            "line": str(self.line) if self.line is not None else None,
            "provider": self.provider,
            "odds": str(self.odds) if self.odds is not None else None,
            "captured_at": self.captured_at.isoformat(),
            "status": self.status,
        }


def _require_aware(stamp: datetime, code: str) -> datetime:
    if not isinstance(stamp, datetime) or stamp.utcoffset() is None:
        raise ValueError(code)
    return stamp


def _clean_odds(value) -> Decimal | None:
    """Accept None (missing), or a finite decimal strictly above 1.0."""
    if value is None:
        return None
    if isinstance(value, bool):
        raise ValueError("ODDS_VALUE_INVALID")
    try:
        odds = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        raise ValueError("ODDS_VALUE_INVALID") from None
    if not odds.is_finite() or odds <= 1:
        raise ValueError("ODDS_VALUE_INVALID")
    return odds


def normalize_quote(*, match_id: str, market_id: str, selection_id: str,
                    provider: str, captured_at: datetime,
                    odds=None, line=None, period: str | None = None,
                    status: str = "AVAILABLE") -> OddsQuote:
    """Validate and normalize one raw observation into an OddsQuote.

    Fail-closed: unknown market/selection/period/line, unlicensed provider and
    invalid odds raise. A missing price (None) is preserved as null.
    """
    if not isinstance(match_id, str) or not match_id.strip() or len(match_id) > 160:
        raise ValueError("MATCH_ID_REQUIRED")
    if provider not in LICENSED_ODDS_PROVIDERS:
        raise ValueError("ODDS_PROVIDER_NOT_LICENSED")
    market = MARKETS.get(market_id)
    if market is None:
        raise ValueError("MARKET_NOT_IN_CATALOG")
    if market_id == "COMBINED":
        validate_combined_selection(selection_id)
    elif selection_id not in market.selections:
        raise ValueError("SELECTION_NOT_IN_CATALOG")
    resolved_period = period if period is not None else market.period
    if resolved_period not in PERIODS:
        raise ValueError("PERIOD_INVALID")
    if period is not None and period != market.period:
        raise ValueError("PERIOD_MISMATCH")
    if market.line_required:
        if line is None:
            raise ValueError("LINE_REQUIRED")
        try:
            cleaned_line = Decimal(str(line))
        except (InvalidOperation, TypeError, ValueError):
            raise ValueError("LINE_INVALID") from None
        if not cleaned_line.is_finite() or cleaned_line not in market.lines:
            raise ValueError("LINE_NOT_IN_CATALOG")
    else:
        if line is not None:
            raise ValueError("LINE_NOT_ALLOWED")
        cleaned_line = None
    if status not in QUOTE_STATUSES:
        raise ValueError("QUOTE_STATUS_INVALID")
    return OddsQuote(match_id.strip(), market_id, selection_id, resolved_period,
                     cleaned_line, provider, _clean_odds(odds),
                     _require_aware(captured_at, "CAPTURED_AT_TIMEZONE_REQUIRED"), status)


# ---------------------------------------------------------------------------
# Card rules: points and counts are separate definitions and separate graders
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class CardPointsPolicy:
    """Bookmaker card-point scale. Values must come from licensed feed data;
    when the caller has no verified scale, the policy is None and card-point
    markets grade UNMEASURED instead of guessing."""
    yellow: Decimal
    red: Decimal

    def points(self, yellow: int, red: int) -> Decimal:
        if type(yellow) is not int or type(red) is not int or yellow < 0 or red < 0:
            raise ValueError("CARD_COUNTS_INVALID")
        return self.yellow * yellow + self.red * red


def card_count(cards: dict | None) -> int | None:
    """Raw card count rule. Expects {"yellow": int, "red": int} or None."""
    if cards is None:
        return None
    yellow, red = cards.get("yellow"), cards.get("red")
    if type(yellow) is not int or type(red) is not int or yellow < 0 or red < 0:
        raise ValueError("CARD_COUNTS_INVALID")
    return yellow + red


def card_points(cards: dict | None, policy: CardPointsPolicy | None) -> Decimal | None:
    """Card-point rule, graded strictly separately from the count rule."""
    if cards is None or policy is None:
        return None
    return policy.points(cards["yellow"], cards["red"])


# ---------------------------------------------------------------------------
# Independence discipline
# ---------------------------------------------------------------------------
def assert_selectors_independent(pairs: tuple[tuple[str, str], ...]) -> None:
    """Reject coupons that would treat related selections as independent.

    pairs: ((match_id, market_id), ...). Raises on duplicate dependency groups
    per match and on declared cross-group correlations per match.
    """
    by_match: dict[str, list[str]] = {}
    for match_id, market_id in pairs:
        if market_id not in MARKETS:
            raise ValueError("MARKET_NOT_IN_CATALOG")
        by_match.setdefault(match_id, []).append(market_id)
    for market_ids in by_match.values():
        seen_groups: set[str] = set()
        for market_id in market_ids:
            group = dependency_group(market_id)
            if group in seen_groups:
                raise ValueError("DEPENDENT_MARKET_DUPLICATE")
            seen_groups.add(group)
        groups = {dependency_group(m) for m in market_ids}
        for pair in CORRELATED_GROUP_PAIRS:
            if pair <= groups:
                raise ValueError("CORRELATED_MARKETS_REQUIRE_JOINT_ODDS")


def estimate_joint_probability(probs: dict[str, float]) -> float:
    """Multiply model probabilities only across verified-independent markets.

    Correlated or same-group markets raise instead of being multiplied; a
    joint estimate must then come from licensed joint quotes or a simulation.
    """
    if not probs:
        raise ValueError("PROBABILITIES_REQUIRED")
    groups: list[str] = []
    for market_id in probs:
        if market_id not in MARKETS:
            raise ValueError("MARKET_NOT_IN_CATALOG")
        groups.append(dependency_group(market_id))
    for i in range(len(groups)):
        for j in range(i + 1, len(groups)):
            if groups[i] == groups[j]:
                raise ValueError("INDEPENDENCE_ASSUMPTION_FORBIDDEN")
            if frozenset({groups[i], groups[j]}) in CORRELATED_GROUP_PAIRS:
                raise ValueError("INDEPENDENCE_ASSUMPTION_FORBIDDEN")
    product = 1.0
    for value in probs.values():
        if not isinstance(value, (int, float)) or isinstance(value, bool) \
                or not isfinite(value) or not 0 < value <= 1:
            raise ValueError("PROBABILITY_INVALID")
        product *= float(value)
    return product


# ---------------------------------------------------------------------------
# Settlement grading (pure; verified results only)
# ---------------------------------------------------------------------------
WON, LOST, PUSH, UNMEASURED = "WON", "LOST", "PUSH", "UNMEASURED"


def _score_pair(result: dict, key: str) -> tuple[int, int] | None:
    value = result.get(key)
    if value is None:
        return None
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        raise ValueError("SCORE_SHAPE_INVALID")
    home, away = value
    if type(home) is not int or type(away) is not int or home < 0 or away < 0:
        raise ValueError("SCORE_INVALID")
    return home, away


def _total_count(result: dict, key: str) -> int | None:
    value = result.get(key)
    if value is None:
        return None
    if isinstance(value, (list, tuple)):
        if len(value) != 2 or any(type(v) is not int or v < 0 for v in value):
            raise ValueError("COUNT_INVALID")
        return sum(value)
    if type(value) is not int or value < 0:
        raise ValueError("COUNT_INVALID")
    return value


def _side_cards(result: dict, side: str) -> dict | None:
    cards = result.get("cards")
    if not isinstance(cards, dict):
        return None
    team = cards.get(side)
    if team is None:
        return None
    if not isinstance(team, dict):
        raise ValueError("CARD_COUNTS_INVALID")
    yellow, red = team.get("yellow"), team.get("red")
    if type(yellow) is not int or type(red) is not int or yellow < 0 or red < 0:
        raise ValueError("CARD_COUNTS_INVALID")
    return {"yellow": yellow, "red": red}


def _over_under(total: Decimal, line: Decimal, selection: str) -> str:
    if selection == "OVER":
        return WON if total > line else LOST
    if selection == "UNDER":
        return WON if total < line else LOST
    raise ValueError("SELECTION_NOT_IN_CATALOG")


def grade_leg(*, market_id: str, selection_id: str, line: Decimal | None,
              result: dict, card_policy: CardPointsPolicy | None = None) -> str:
    """Grade one leg against a verified result. Returns WON/LOST/PUSH/UNMEASURED.

    Missing technical fields yield UNMEASURED (null policy): the leg stays
    pending until licensed data arrives; it is never guessed from scores.
    """
    market = MARKETS.get(market_id)
    if market is None:
        raise ValueError("MARKET_NOT_IN_CATALOG")
    if result.get("status") != "FINAL" or result.get("regulation_verified") is not True:
        return UNMEASURED
    grade = market.grade

    if grade == "COMBINED":
        outcome = WON
        for part_market, part_selection, part_line in validate_combined_selection(selection_id):
            part = grade_leg(market_id=part_market, selection_id=part_selection,
                             line=part_line, result=result, card_policy=card_policy)
            if part == LOST:
                return LOST
            if part == UNMEASURED:
                outcome = UNMEASURED
            elif part == PUSH and outcome == WON:
                outcome = PUSH
        return outcome

    if grade in ("SCORE_1X2", "SCORE_DOUBLE_CHANCE", "SCORE_DRAW_NO_BET",
                 "HT_SCORE_1X2", "SH_SCORE_1X2"):
        key = {"SCORE_1X2": "score", "SCORE_DOUBLE_CHANCE": "score",
               "SCORE_DRAW_NO_BET": "score", "HT_SCORE_1X2": "first_half_score",
               "SH_SCORE_1X2": "second_half_score"}[grade]
        pair = _score_pair(result, key)
        if pair is None:
            return UNMEASURED
        home, away = pair
        outcome = "1" if home > away else "X" if home == away else "2"
        if grade in ("SCORE_1X2", "HT_SCORE_1X2", "SH_SCORE_1X2"):
            return WON if selection_id == outcome else LOST
        if grade == "SCORE_DRAW_NO_BET":
            if outcome == "X":
                return PUSH  # stake returned; payout factor 1.0
            return WON if selection_id == outcome else LOST
        covered = {"1X": ("1", "X"), "X2": ("X", "2"), "12": ("1", "2")}[selection_id]
        return WON if outcome in covered else LOST

    if grade == "GOAL_LINE":
        pair = _score_pair(result, "score")
        if pair is None or line is None:
            return UNMEASURED
        return _over_under(Decimal(sum(pair)), line, selection_id)

    if grade == "BTTS":
        pair = _score_pair(result, "score")
        if pair is None:
            return UNMEASURED
        both = pair[0] > 0 and pair[1] > 0
        return WON if (selection_id == "YES") == both else LOST

    if grade in ("CORNER_LINE", "FIRST_HALF_CORNER_LINE"):
        key = "corners" if grade == "CORNER_LINE" else "first_half_corners"
        total = _total_count(result, key)
        if total is None or line is None:
            return UNMEASURED
        return _over_under(Decimal(total), line, selection_id)

    if grade == "FIRST_CORNER":
        value = result.get("first_corner")
        if value is None:
            return UNMEASURED
        if value not in ("HOME", "AWAY", "NONE"):
            raise ValueError("FIRST_CORNER_INVALID")
        return WON if selection_id == value else LOST

    if grade == "CARD_COUNT_LINE":
        home, away = _side_cards(result, "home"), _side_cards(result, "away")
        if home is None or away is None or line is None:
            return UNMEASURED
        total = Decimal(card_count(home) + card_count(away))
        return _over_under(total, line, selection_id)

    if grade == "CARD_POINTS_LINE":
        home, away = _side_cards(result, "home"), _side_cards(result, "away")
        if home is None or away is None or card_policy is None or line is None:
            return UNMEASURED  # unverified point scale stays null, never guessed
        total = card_points(home, card_policy) + card_points(away, card_policy)
        return _over_under(total, line, selection_id)

    if grade == "TEAM_CARD_COUNT_LINE":
        side, _, direction = selection_id.partition("_")
        team = _side_cards(result, side.lower())
        if team is None or line is None:
            return UNMEASURED
        return _over_under(Decimal(card_count(team)), line, direction)

    if grade == "RED_CARD_LINE":
        reds = _total_count(result, "red_cards")
        if reds is None and result.get("cards") is not None:
            home, away = _side_cards(result, "home"), _side_cards(result, "away")
            if home is not None and away is not None:
                reds = home["red"] + away["red"]
        if reds is None or line is None:
            return UNMEASURED
        return _over_under(Decimal(reds), line, selection_id)

    raise ValueError("GRADING_RULE_UNKNOWN")
