from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from app.analysis import v105_coupon_engine as eng
from app.analysis.v105_market_catalog import CardPointsPolicy

NOW = datetime(2026, 12, 19, 12, 0, tzinfo=timezone.utc)


def wallet(balance="500"):
    w = eng.Wallet("user-1", Decimal(balance))
    return w


def spec(match_id, market_id, selection_id, odds, **extra):
    s = dict(match_id=match_id, market_id=market_id, selection_id=selection_id,
             provider="bzzoiro", captured_at=NOW - timedelta(hours=1),
             odds=None if odds is None else Decimal(str(odds)))
    s.update(extra)
    return s


def build(w=None, specs=None, stake="50", **kwargs):
    return eng.build_coupon(specs or [spec("m1", "MATCH_RESULT", "1", "2.00"),
                                      spec("m2", "BTTS", "YES", "1.80")],
                            w or wallet(), kind="BALANCED", stake=stake, now=NOW, **kwargs)


def test_wallet_add_and_bounds():
    w = wallet("0")
    assert w.add("120.50") == Decimal("120.50")
    with pytest.raises(ValueError, match="AMOUNT_MUST_BE_POSITIVE"):
        w.add("0")
    with pytest.raises(ValueError, match="AMOUNT_MUST_BE_POSITIVE"):
        w.add("-5")
    with pytest.raises(ValueError, match="AMOUNT_INVALID"):
        w.add("abc")
    w2 = eng.Wallet("u", Decimal(str(eng.MAX_WALLET_BALANCE - 1)))
    with pytest.raises(ValueError, match="VIRTUAL_BALANCE_CAP"):
        w2.add("2")


def test_build_debits_stake_and_multiplies_odds():
    w = wallet()
    coupon = build(w)
    assert coupon.total_odds == Decimal("3.6000")
    assert coupon.status == eng.OPEN
    assert w.balance == Decimal("450")
    assert coupon.legs[0].odds == Decimal("2.00")


def test_build_rejects_bad_kinds_and_stakes():
    w = wallet()
    with pytest.raises(ValueError, match="COUPON_KIND_INVALID"):
        eng.build_coupon([spec("m1", "MATCH_RESULT", "1", "2.0")], w, kind="RISKY", stake="10", now=NOW)
    with pytest.raises(eng.InsufficientVirtualBalance):
        eng.build_coupon([spec("m1", "MATCH_RESULT", "1", "2.0")], wallet("5"), kind="SAFE", stake="10", now=NOW)
    assert wallet("5").balance == Decimal("5")  # failed build never debits


def test_build_enforces_dependency_rules():
    w = wallet()
    with pytest.raises(ValueError, match="DEPENDENT_MARKET_DUPLICATE"):
        eng.build_coupon([spec("m1", "MATCH_RESULT", "1", "2.0"),
                          spec("m1", "DOUBLE_CHANCE", "1X", "1.2")], w, kind="SAFE", stake="10", now=NOW)
    with pytest.raises(ValueError, match="CORRELATED_MARKETS_REQUIRE_JOINT_ODDS"):
        eng.build_coupon([spec("m1", "MATCH_RESULT", "1", "2.0"),
                          spec("m1", "TOTAL_GOALS", "OVER", "1.9", line="2.5")], w, kind="SAFE", stake="10", now=NOW)
    assert w.balance == Decimal("500")


def test_unpriced_leg_keeps_total_odds_null():
    w = wallet()
    coupon = build(w, specs=[spec("m1", "MATCH_RESULT", "1", "2.00"),
                             spec("m2", "BTTS", "YES", None)])
    assert coupon.total_odds is None
    assert w.balance == Decimal("450")  # stake still debited; price stays null


def test_settlement_requires_verified_results():
    w = wallet()
    coupon = build(w)
    settled = eng.settle_coupon(coupon, {}, now=NOW + timedelta(days=1))
    assert all(leg.status == "PENDING" for leg in settled.legs)
    assert settled.status == eng.PARTIALLY_SETTLED
    unverified = {"m1": {"status": "FINAL", "regulation_verified": False, "score": [1, 0]},
                  "m2": {"status": "FINAL", "regulation_verified": True, "score": [1, 0]}}
    settled = eng.settle_coupon(coupon, unverified, now=NOW + timedelta(days=1))
    assert settled.legs[0].status == "PENDING"  # unverified stays pending
    assert settled.legs[1].status == "LOST"


def test_settlement_win_pays_and_credits():
    w = wallet()
    coupon = build(w)  # stake 50, odds 3.60
    results = {"m1": {"status": "FINAL", "regulation_verified": True, "score": [1, 0]},
               "m2": {"status": "FINAL", "regulation_verified": True, "score": [2, 1]}}
    settled = eng.settle_coupon(coupon, results, now=NOW + timedelta(days=1))
    assert settled.status == eng.SETTLED_WON
    assert settled.payout == Decimal("180.00")
    settled, w = eng.apply_settlement(settled, w)
    assert w.balance == Decimal("450") + Decimal("180.00")


def test_settlement_loss_and_draw_no_bet_push():
    w = wallet()
    coupon = build(w)
    results = {"m1": {"status": "FINAL", "regulation_verified": True, "score": [0, 1]},
               "m2": {"status": "FINAL", "regulation_verified": True, "score": [2, 1]}}
    settled = eng.settle_coupon(coupon, results, now=NOW + timedelta(days=1))
    assert settled.status == eng.SETTLED_LOST
    settled, w = eng.apply_settlement(settled, w)
    assert w.balance == Decimal("450")

    w2 = wallet()
    dnb = eng.build_coupon([spec("m1", "DRAW_NO_BET", "1", "1.90"),
                            spec("m2", "MATCH_RESULT", "1", "2.00")], w2, kind="VALUE", stake="20", now=NOW)
    results = {"m1": {"status": "FINAL", "regulation_verified": True, "score": [1, 1]},
               "m2": {"status": "FINAL", "regulation_verified": True, "score": [1, 0]}}
    settled = eng.settle_coupon(dnb, results, now=NOW + timedelta(days=1))
    assert settled.status == eng.SETTLED_WON
    assert settled.legs[0].status == "PUSH" and settled.legs[0].payout_factor == Decimal("1")
    assert settled.payout == Decimal("40.00")  # 20 * (1.0 * 2.00); the draw leg returns its factor
    settled, w2 = eng.apply_settlement(settled, w2)
    assert w2.balance == Decimal("520")  # 500 - 20 stake + 40 payout


def test_unpriced_winner_is_not_paid_from_invented_price():
    w = wallet()
    coupon = build(w, specs=[spec("m1", "MATCH_RESULT", "1", None)])
    results = {"m1": {"status": "FINAL", "regulation_verified": True, "score": [1, 0]}}
    settled = eng.settle_coupon(coupon, results, now=NOW + timedelta(days=1))
    assert settled.status == eng.UNPRICED
    assert settled.payout is None


def test_card_policy_flows_into_settlement():
    w = wallet()
    coupon = eng.build_coupon([spec("m1", "TOTAL_CARDS_POINTS", "UNDER", "1.90", line="4.5")],
                              w, kind="SAFE", stake="10", now=NOW)
    result = {"m1": {"status": "FINAL", "regulation_verified": True, "score": [1, 0],
                     "cards": {"home": {"yellow": 2, "red": 1}, "away": {"yellow": 1, "red": 0}}}}
    policy = CardPointsPolicy(yellow=Decimal("1"), red=Decimal("2"))
    settled = eng.settle_coupon(coupon, result, now=NOW + timedelta(days=1), card_policy=policy)
    # home 2Y1R = 4 points, away 1Y = 1 point -> 5 points > 4.5 -> the UNDER leg loses.
    assert settled.legs[0].status == "LOST"
    assert settled.status == eng.SETTLED_LOST
    settled_nopolicy = eng.settle_coupon(coupon, result, now=NOW + timedelta(days=1))
    assert settled_nopolicy.legs[0].status == "PENDING"  # no verified scale -> stays pending


def test_history_and_performance():
    w = wallet()
    coupons = [build(w)]
    results = {"m1": {"status": "FINAL", "regulation_verified": True, "score": [1, 0]},
               "m2": {"status": "FINAL", "regulation_verified": True, "score": [2, 1]}}
    coupons.append(eng.apply_settlement(eng.settle_coupon(coupons[0], results, now=NOW + timedelta(days=1)), w)[0])
    history = eng.coupon_history(coupons)
    assert len(history) == 2
    assert all(row["virtual"] is True and row["real_money"] is False for row in history)
    report = eng.performance(coupons, now=NOW + timedelta(days=2))
    assert report["coupons"] == 2
    assert report["settled"] == 1 and report["won"] == 1
    assert report["hit_rate"] == 1.0
    assert report["publishable"] is False
    with pytest.raises(ValueError, match="PERFORMANCE_WINDOW"):
        eng.performance(coupons, now=NOW, days=14)
