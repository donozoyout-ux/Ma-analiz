from datetime import datetime, timezone
from types import SimpleNamespace
import pytest
from app.jobs.v77_technical_audit import audit, available

STAMP = datetime(2026, 1, 1, tzinfo=timezone.utc)


def game(**kw):
    row = dict(technical_observed_at=STAMP, home_corners=0, away_corners=0,
               first_half_home_corners=0, first_half_away_corners=0,
               home_yellow_cards=0, away_yellow_cards=0,
               home_red_cards=0, away_red_cards=0, referee="Referee")
    row.update(kw)
    return row


@pytest.mark.parametrize("value", [None, False, -1, "0", 0.0])
def test_missing_or_invalid_not_zero(value):
    result = available(game(away_corners=value))
    assert not result["corners"]
    assert result["red_cards"]


def test_real_zero_and_timestamp():
    assert all(available(game()).values())
    assert not any(available(game(technical_observed_at=None)).values())
    assert not any(available(game(technical_observed_at="2026-01-01")).values())


def test_audit_counts_pairs_and_missing():
    rows = [game(), game(away_yellow_cards=None), game(referee=None)]
    archive = SimpleNamespace(pin="test", parts=[dict(league="de.bl1", season="2025-2026", rows=3)],
                              partition=lambda i: rows)
    result = audit(archive)
    assert result["matches"] == 3
    assert result["full_technical"] == 1
    assert result["incomplete"] == 2
    assert result["available"]["corners"] == 3
    assert result["missing"]["yellow_cards"] == 1
    assert result["missing"]["referee"] == 1
    assert result["partitions"][0]["full_technical"] == 1
    assert result["provider_requests"] == result["r2_writes"] == result["database_writes"] == 0
    assert result["training"] is False


def test_row_count_mismatch():
    archive = SimpleNamespace(pin="test", parts=[dict(league="de.bl1", season="2025-2026", rows=2)],
                              partition=lambda i: [game()])
    with pytest.raises(ValueError, match="PARTITION_COUNT_MISMATCH"):
        audit(archive)
