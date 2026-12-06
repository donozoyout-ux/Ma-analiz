from datetime import datetime, timezone

import httpx
import pytest

from scripts import bzzoiro_bulk_phase2 as phase2


def test_request_reservation_persists_across_restart_and_respects_safe_cap(tmp_path):
    path = tmp_path / "quota.json"
    phase2.save(path, {"day":datetime.now(timezone.utc).date().isoformat(), "used":5999, "attempts":0})
    request = httpx.Request("GET", phase2.ORIGIN + "events/1/stats/")
    phase2.Budget(path).request(request)
    resumed = phase2.Budget(path)
    assert resumed.state["used"] == 6000
    with pytest.raises(phase2.Pause, match="DAILY_SAFE_LIMIT"):
        resumed.request(request)
    assert resumed.attempts == 0


def test_provider_429_and_retry_are_persisted(tmp_path):
    path = tmp_path / "quota.json"
    phase2.save(path, {"day":datetime.now(timezone.utc).date().isoformat(), "used":23, "attempts":0})
    request = httpx.Request("GET", phase2.ORIGIN + "events/1/stats/")
    budget = phase2.Budget(path)
    budget.response(httpx.Response(429, request=request, headers={"Retry-After":"8"},
                                  json={"code":"rate_limited"}))
    with pytest.raises(phase2.Pause, match="RETRY_AFTER_PENDING"):
        phase2.Budget(path).request(request)
    with pytest.raises(phase2.Pause, match="PROVIDER_QUOTA_EXHAUSTED"):
        budget.response(httpx.Response(429, request=request, headers={"Retry-After":"7500"},
                                      json={"code":"taster_exhausted"}))
    assert phase2.load(path)["used"] == 6000


def test_archive_cache_replaces_contaminated_card_counts_and_preserves_zeros():
    row = dict(provider_match_id="1",home_yellow_cards=4,home_red_cards=5)
    payload = {"event_id":1,"stats":{"home":{"yellow_cards":0,"corner_kicks":3},
                                     "first_half":{"home":{"corner_kicks":0}}}}
    phase2.enrich_statistics(row,payload,"2026-12-06T14:00:00+00:00")
    assert row["home_yellow_cards"] == row["first_half_home_corners"] == 0
    assert row["home_red_cards"] is None
    assert row["away_corners"] is None
    assert len(row["statistics_payload_sha256"]) == 64
    with pytest.raises(ValueError, match="STATISTICS_ID_MISMATCH"):
        phase2.enrich_statistics(row,{"event_id":2},"2026-12-06T14:00:00+00:00")
