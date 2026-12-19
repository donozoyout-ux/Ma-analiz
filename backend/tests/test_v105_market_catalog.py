from datetime import datetime, timezone
from decimal import Decimal

import pytest

from app.analysis import v105_market_catalog as cat


NOW = datetime(2026, 12, 19, 12, 0, tzinfo=timezone.utc)


def quote(**overrides):
    spec = dict(match_id="m1", market_id="MATCH_RESULT", selection_id="1",
                provider="bzzoiro", captured_at=NOW, odds=Decimal("2.10"))
    spec.update(overrides)
    return cat.normalize_quote(**spec)


def test_catalog_covers_required_markets():
    required = {"MATCH_RESULT", "DOUBLE_CHANCE", "DRAW_NO_BET", "TOTAL_GOALS", "BTTS",
                "FIRST_HALF_RESULT", "SECOND_HALF_RESULT", "TOTAL_CORNERS", "FIRST_CORNER",
                "FIRST_HALF_TOTAL_CORNERS", "TOTAL_CARDS", "TOTAL_CARDS_POINTS",
                "TEAM_CARDS", "RED_CARDS", "COMBINED"}
    assert required <= set(cat.MARKETS)
    for market in cat.MARKETS.values():
        assert market.period in cat.PERIODS
        assert market.label_tr


def test_corner_lines_include_7_5():
    assert Decimal("7.5") in cat.market_lines("TOTAL_CORNERS")
    assert Decimal("7.5") in cat.market_lines("FIRST_HALF_TOTAL_CORNERS")


def test_quote_carries_required_market_fields():
    import dataclasses
    fields = {f.name for f in dataclasses.fields(cat.OddsQuote)}
    # The catalog market record must expose exactly the mandated fields
    # (plus match_id tying the observation to its fixture).
    assert {"market_id", "selection_id", "period", "line", "provider",
            "odds", "captured_at", "status", "match_id"} <= fields
    d = quote().as_dict()
    for key in ("market_id", "selection_id", "period", "line", "provider",
                "odds", "captured_at", "status"):
        assert key in d


def test_quote_normalization_and_null_policy():
    q = quote()
    assert q.odds == Decimal("2.10") and q.period == "FULL" and q.line is None
    missing = quote(market_id="TOTAL_GOALS", selection_id="OVER", line="2.5", odds=None)
    assert missing.odds is None  # missing odds stay null, never fabricated
    assert quote(selection_id="X").selection_id == "X"


def test_unlicensed_provider_rejected():
    with pytest.raises(ValueError, match="ODDS_PROVIDER_NOT_LICENSED"):
        quote(provider="scraper")
    with pytest.raises(ValueError, match="ODDS_PROVIDER_NOT_LICENSED"):
        quote(provider="goaloo")


def test_invalid_quotes_rejected():
    with pytest.raises(ValueError, match="MARKET_NOT_IN_CATALOG"):
        quote(market_id="NOPE")
    with pytest.raises(ValueError, match="SELECTION_NOT_IN_CATALOG"):
        quote(selection_id="3")
    with pytest.raises(ValueError, match="PERIOD_MISMATCH"):
        quote(market_id="FIRST_HALF_RESULT", period="FULL")
    with pytest.raises(ValueError, match="LINE_REQUIRED"):
        quote(market_id="TOTAL_GOALS", selection_id="OVER")
    with pytest.raises(ValueError, match="LINE_NOT_IN_CATALOG"):
        quote(market_id="TOTAL_GOALS", selection_id="OVER", line="2.25")
    with pytest.raises(ValueError, match="LINE_NOT_ALLOWED"):
        quote(line="2.5")
    with pytest.raises(ValueError, match="ODDS_VALUE_INVALID"):
        quote(odds=1)
    with pytest.raises(ValueError, match="ODDS_VALUE_INVALID"):
        quote(odds="abc")
    with pytest.raises(ValueError, match="CAPTURED_AT_TIMEZONE_REQUIRED"):
        quote(captured_at=datetime(2026, 12, 19))
    with pytest.raises(ValueError, match="QUOTE_STATUS_INVALID"):
        quote(status="LEAKED")


def test_card_points_and_counts_are_separate_rules():
    policy = cat.CardPointsPolicy(yellow=Decimal("1"), red=Decimal("2"))
    cards = {"yellow": 2, "red": 1}
    assert cat.card_count(cards) == 3
    assert cat.card_points(cards, policy) == Decimal("4")
    assert cat.card_points(cards, None) is None  # unverified scale stays null
    with pytest.raises(ValueError, match="CARD_COUNTS_INVALID"):
        cat.card_count({"yellow": -1, "red": 0})
    result = dict(status="FINAL", regulation_verified=True,
                  cards={"home": {"yellow": 2, "red": 1}, "away": {"yellow": 0, "red": 0}})
    # 3 cards total: under 3.5 wins on the count rule ...
    assert cat.grade_leg(market_id="TOTAL_CARDS", selection_id="UNDER", line=Decimal("3.5"), result=result) == "WON"
    # ... while 4 points lose the 3.5 points line: the rules really differ.
    assert cat.grade_leg(market_id="TOTAL_CARDS_POINTS", selection_id="UNDER",
                         line=Decimal("3.5"), result=result, card_policy=policy) == "LOST"
    assert cat.grade_leg(market_id="TOTAL_CARDS_POINTS", selection_id="UNDER",
                         line=Decimal("3.5"), result=result) == "UNMEASURED"


def test_dependency_groups_and_correlations():
    assert cat.dependency_group("MATCH_RESULT") == "FULL_RESULT"
    assert cat.dependency_group("DOUBLE_CHANCE") == "FULL_RESULT"
    cat.assert_selectors_independent((("m1", "MATCH_RESULT"), ("m2", "TOTAL_GOALS")))
    with pytest.raises(ValueError, match="DEPENDENT_MARKET_DUPLICATE"):
        cat.assert_selectors_independent((("m1", "MATCH_RESULT"), ("m1", "DOUBLE_CHANCE")))
    with pytest.raises(ValueError, match="CORRELATED_MARKETS_REQUIRE_JOINT_ODDS"):
        cat.assert_selectors_independent((("m1", "MATCH_RESULT"), ("m1", "TOTAL_GOALS")))
    with pytest.raises(ValueError, match="CORRELATED_MARKETS_REQUIRE_JOINT_ODDS"):
        cat.assert_selectors_independent((("m1", "TOTAL_CARDS"), ("m1", "TOTAL_CORNERS")))


def test_joint_probability_refuses_independence_assumption():
    # Match result and first-half result are separate outcomes: multiplication allowed.
    assert cat.estimate_joint_probability({"MATCH_RESULT": 0.5, "FIRST_HALF_RESULT": 0.4}) == pytest.approx(0.2)
    # Same dependency group, declared correlation, and goals/BTTS sharing one
    # goal process all refuse the independence assumption.
    with pytest.raises(ValueError, match="INDEPENDENCE_ASSUMPTION_FORBIDDEN"):
        cat.estimate_joint_probability({"MATCH_RESULT": 0.5, "DOUBLE_CHANCE": 0.8})
    with pytest.raises(ValueError, match="INDEPENDENCE_ASSUMPTION_FORBIDDEN"):
        cat.estimate_joint_probability({"TOTAL_GOALS": 0.6, "BTTS": 0.5})
    with pytest.raises(ValueError, match="INDEPENDENCE_ASSUMPTION_FORBIDDEN"):
        cat.estimate_joint_probability({"MATCH_RESULT": 0.5, "BTTS": 0.4})


def test_combined_selection_validation():
    parts = cat.validate_combined_selection("MATCH_RESULT:1;TOTAL_GOALS:OVER@2.5")
    assert parts == (("MATCH_RESULT", "1", None), ("TOTAL_GOALS", "OVER", Decimal("2.5")))
    with pytest.raises(ValueError, match="COMBINED_PARTS_DEPENDENT"):
        cat.validate_combined_selection("MATCH_RESULT:1;DOUBLE_CHANCE:1X")
    with pytest.raises(ValueError, match="COMBINED_PART_LINE_REQUIRED"):
        cat.validate_combined_selection("MATCH_RESULT:1;TOTAL_GOALS:OVER")
    with pytest.raises(ValueError, match="COMBINED_NEEDS_AT_LEAST_TWO_PARTS"):
        cat.validate_combined_selection("MATCH_RESULT:1")


def test_grading_full_time_and_halves():
    result = dict(status="FINAL", regulation_verified=True, score=[2, 1],
                  first_half_score=[1, 0], second_half_score=[1, 1])
    assert cat.grade_leg(market_id="MATCH_RESULT", selection_id="1", line=None, result=result) == "WON"
    assert cat.grade_leg(market_id="MATCH_RESULT", selection_id="2", line=None, result=result) == "LOST"
    assert cat.grade_leg(market_id="DOUBLE_CHANCE", selection_id="1X", line=None, result=result) == "WON"
    assert cat.grade_leg(market_id="DOUBLE_CHANCE", selection_id="X2", line=None, result=result) == "LOST"
    assert cat.grade_leg(market_id="FIRST_HALF_RESULT", selection_id="X", line=None, result=result) == "LOST"
    assert cat.grade_leg(market_id="SECOND_HALF_RESULT", selection_id="X", line=None, result=result) == "WON"
    draw = dict(status="FINAL", regulation_verified=True, score=[1, 1])
    assert cat.grade_leg(market_id="MATCH_RESULT", selection_id="1", line=None, result=draw) == "LOST"
    assert cat.grade_leg(market_id="DRAW_NO_BET", selection_id="1", line=None, result=draw) == "PUSH"
    assert cat.grade_leg(market_id="DRAW_NO_BET", selection_id="2", line=None,
                         result=dict(status="FINAL", regulation_verified=True, score=[0, 1])) == "WON"


def test_grading_goals_btts_corners_and_missing_data():
    result = dict(status="FINAL", regulation_verified=True, score=[2, 1], corners=[5, 6],
                  first_half_corners=[2, 3], first_corner="HOME",
                  cards={"home": {"yellow": 1, "red": 0}, "away": {"yellow": 2, "red": 1}},
                  red_cards=1)
    assert cat.grade_leg(market_id="TOTAL_GOALS", selection_id="OVER", line=Decimal("2.5"), result=result) == "WON"
    assert cat.grade_leg(market_id="TOTAL_GOALS", selection_id="UNDER", line=Decimal("3.5"), result=result) == "WON"
    assert cat.grade_leg(market_id="BTTS", selection_id="YES", line=None, result=result) == "WON"
    assert cat.grade_leg(market_id="BTTS", selection_id="NO", line=None, result=result) == "LOST"
    # 11 corners: over 7.5 wins, over 11.5 loses, under 11.5 wins.
    assert cat.grade_leg(market_id="TOTAL_CORNERS", selection_id="OVER", line=Decimal("7.5"), result=result) == "WON"
    assert cat.grade_leg(market_id="TOTAL_CORNERS", selection_id="OVER", line=Decimal("11.5"), result=result) == "LOST"
    assert cat.grade_leg(market_id="TOTAL_CORNERS", selection_id="UNDER", line=Decimal("11.5"), result=result) == "WON"
    assert cat.grade_leg(market_id="FIRST_CORNER", selection_id="HOME", line=None, result=result) == "WON"
    assert cat.grade_leg(market_id="FIRST_HALF_TOTAL_CORNERS", selection_id="UNDER",
                         line=Decimal("7.5"), result=result) == "WON"
    assert cat.grade_leg(market_id="TEAM_CARDS", selection_id="AWAY_OVER", line=Decimal("2.5"), result=result) == "WON"
    assert cat.grade_leg(market_id="TEAM_CARDS", selection_id="HOME_UNDER", line=Decimal("2.5"), result=result) == "WON"
    assert cat.grade_leg(market_id="RED_CARDS", selection_id="UNDER", line=Decimal("1.5"), result=result) == "WON"
    # Missing technical data stays UNMEASURED, never guessed from the score.
    bare = dict(status="FINAL", regulation_verified=True, score=[2, 1])
    for market, selection, line in [("TOTAL_CORNERS", "OVER", Decimal("9.5")),
                                    ("FIRST_CORNER", "HOME", None),
                                    ("TOTAL_CARDS", "OVER", Decimal("3.5")),
                                    ("RED_CARDS", "OVER", Decimal("0.5")),
                                    ("FIRST_HALF_RESULT", "1", None)]:
        assert cat.grade_leg(market_id=market, selection_id=selection, line=line, result=bare) == "UNMEASURED"


def test_grading_requires_verified_result():
    unverified = dict(status="FINAL", regulation_verified=False, score=[2, 1])
    assert cat.grade_leg(market_id="MATCH_RESULT", selection_id="1", line=None, result=unverified) == "UNMEASURED"
    live = dict(status="LIVE", regulation_verified=True, score=[2, 1])
    assert cat.grade_leg(market_id="MATCH_RESULT", selection_id="1", line=None, result=live) == "UNMEASURED"


def test_combined_grading():
    result = dict(status="FINAL", regulation_verified=True, score=[2, 1])
    selection = "MATCH_RESULT:1;TOTAL_GOALS:OVER@1.5"
    assert cat.grade_leg(market_id="COMBINED", selection_id=selection, line=None, result=result) == "WON"
    losing = "MATCH_RESULT:2;TOTAL_GOALS:OVER@1.5"
    assert cat.grade_leg(market_id="COMBINED", selection_id=losing, line=None, result=result) == "LOST"
    partial = "MATCH_RESULT:1;TOTAL_CORNERS:OVER@7.5"
    assert cat.grade_leg(market_id="COMBINED", selection_id=partial, line=None, result=result) == "UNMEASURED"
