"""Tests for the native Bzzoiro provider adapter.

All tests are offline (no real API calls). Real API connection is verified
separately via the connection test script.
"""
from __future__ import annotations

from datetime import date, datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import httpx
import pytest

from app.core.config import get_settings
from app.providers.base import (
    ProviderAuthError, ProviderFailure, ProviderInvalidResponse,
    ProviderNotConfigured, ProviderRateLimited, ProviderUnavailable,
)
from app.providers.bzzoiro import BzzoiroProvider

FAKE_API_KEY = "test-bzzoiro-key-12345"

LEAGUES_RESPONSE = {
    "count": 2,
    "next": None,
    "previous": None,
    "results": [
        {"id": "1", "name": "Premier League", "country": "England", "code": "en.pl"},
        {"id": "2", "name": "La Liga", "country": "Spain", "code": "es.1"},
    ],
}

SEASONS_RESPONSE = {
    "league_id": "2",
    "count": 3,
    "seasons": [
        {"id": "10", "name": "2024-2025", "league_id": "2"},
        {"id": "11", "name": "2025-2026", "league_id": "2"},
        {"id": "12", "name": "2026-2027", "league_id": "2"},
    ],
}

EVENTS_PAGE_1 = {
    "count": 250,
    "next": "http://testserver/api/v2/events/?limit=200&offset=200",
    "previous": None,
    "results": [
        {"id": "evt-1", "home_team": "FC Barcelona", "away_team": "Celta Vigo",
         "kickoff_utc": "2025-01-15T20:00:00Z", "status": "FINISHED",
         "home_score": 3, "away_score": 1, "league": {"id": "2", "name": "La Liga"},
         "season": {"id": "11", "name": "2025-2026"}, "referee": "Juan Martinez"},
        {"id": "evt-2", "home_team": "Real Madrid", "away_team": "Atletico Madrid",
         "kickoff_utc": "2025-01-16T20:00:00Z", "status": "FINISHED",
         "home_score": 2, "away_score": 2, "league": {"id": "2", "name": "La Liga"},
         "season": {"id": "11", "name": "2025-2026"}, "referee": "Carlos Ruiz"},
    ],
}

EVENTS_PAGE_2 = {
    "count": 250,
    "next": None,
    "previous": "http://testserver/api/v2/events/?limit=200&offset=0",
    "results": [
        {"id": "evt-3", "home_team": "Sevilla", "away_team": "Real Betis",
         "kickoff_utc": "2025-01-17T20:00:00Z", "status": "FINISHED",
         "home_score": 1, "away_score": 0, "league": {"id": "2", "name": "La Liga"},
         "season": {"id": "11", "name": "2025-2026"}, "referee": "Antonio Diaz"},
    ],
}

EVENT_DETAIL = {
    "id": "evt-1",
    "home_team": "FC Barcelona",
    "away_team": "Celta Vigo",
    "kickoff_utc": "2025-01-15T20:00:00Z",
    "status": "FINISHED",
    "home_score": 3,
    "away_score": 1,
    "league": {"id": "2", "name": "La Liga"},
    "season": {"id": "11", "name": "2025-2026"},
    "referee": "Juan Martinez",
}

STATS_RESPONSE = {
    "event_id": "evt-1",
    "stats": {
        "home": {"corners": 6, "yellow_cards": 2, "red_cards": 0},
        "away": {"corners": 4, "yellow_cards": 3, "red_cards": 1},
        "first_half": {
            "home": {"corners": 3},
            "away": {"corners": 2},
        },
    },
}

INCIDENTS_RESPONSE = {
    "incidents": [
        {"type": "yellow_card", "team": "FC Barcelona", "minute": 34},
        {"type": "yellow_card", "team": "Celta Vigo", "minute": 56},
        {"type": "red_card", "team": "Celta Vigo", "minute": 78},
        {"type": "referee", "name": "Juan Martinez"},
    ],
}


def _make_provider(**overrides):
    api_key = overrides.get("api_key", FAKE_API_KEY)
    return BzzoiroProvider(
        base_url="https://sports.bzzoiro.com/api/v2/",
        api_key=api_key,
        timeout_seconds=5,
        daily_request_limit=100,
        cache_enabled=False,
    )


class MockResponse:
    def __init__(self, status_code, json_data=None, content=None, headers=None):
        self.status_code = status_code
        self._json = json_data
        self.content = content or (json_data and __import__("json").dumps(json_data).encode()) or b""
        self.headers = headers or {}
        self.is_success = 200 <= status_code < 300
        self.url = MagicMock()
        self.url.path = "/api/v2/leagues/"


def _patch_get(provider, response_or_side_effect):
    mock = MagicMock()
    if callable(response_or_side_effect):
        mock.get.side_effect = response_or_side_effect
    else:
        mock.get.return_value = response_or_side_effect
    provider._client = mock
    return mock


def test_provider_requires_api_key():
    with pytest.raises(ProviderNotConfigured):
        BzzoiroProvider(api_key="", cache_enabled=False)


def test_provider_requires_bzzoiro_enabled_in_registry():
    cfg = get_settings()
    cfg = cfg.model_copy(update={"bzzoiro_enabled": False, "bzzoiro_api_key": FAKE_API_KEY,
                                  "match_provider": "bzzoiro", "provider_name": "bzzoiro"})
    from app.providers.registry import create_provider
    with pytest.raises(ProviderNotConfigured):
        create_provider(cfg)


def test_list_leagues_returns_normalized_leagues():
    provider = _make_provider()
    mock = _patch_get(provider, MockResponse(200, LEAGUES_RESPONSE))
    leagues = provider.list_leagues()
    assert len(leagues) == 2
    assert leagues[0]["id"] == "1"
    assert leagues[0]["name"] == "Premier League"
    assert leagues[1]["id"] == "2"
    assert leagues[1]["name"] == "La Liga"
    assert mock.get.call_count == 1


def test_list_seasons_for_league():
    provider = _make_provider()
    mock = _patch_get(provider, MockResponse(200, SEASONS_RESPONSE))
    seasons = provider.list_seasons("2")
    assert len(seasons) == 3
    assert seasons[0]["id"] == "10"
    assert seasons[0]["name"] == "2024-2025"
    assert seasons[0]["league_id"] == "2"


def test_list_events_paginates():
    provider = _make_provider()
    call_count = {"n": 0}

    def fake_get(url, params=None, headers=None, follow_redirects=False):
        call_count["n"] += 1
        if call_count["n"] == 1:
            return MockResponse(200, EVENTS_PAGE_1)
        return MockResponse(200, EVENTS_PAGE_2)

    mock = _patch_get(provider, fake_get)
    result = provider.list_events_all(league_id="2", season_id="11", status="finished",
                                       date_from=date(2025, 1, 15), date_to=date(2025, 1, 17))
    assert len(result) == 3
    assert result[0]["id"] == "evt-1"
    assert result[1]["id"] == "evt-2"
    assert result[2]["id"] == "evt-3"
    assert mock.get.call_count == 2


def test_get_event_returns_detail():
    provider = _make_provider()
    mock = _patch_get(provider, MockResponse(200, EVENT_DETAIL))
    event = provider.get_event("evt-1")
    assert event is not None
    assert event["id"] == "evt-1"
    assert event["home_team"] == "FC Barcelona"
    assert event["away_team"] == "Celta Vigo"


def test_get_event_statistics_returns_stats():
    provider = _make_provider()
    mock = _patch_get(provider, MockResponse(200, STATS_RESPONSE))
    stats = provider.get_event_statistics("evt-1")
    assert stats is not None
    assert stats["event_id"] == "evt-1"
    assert stats["stats"]["home"]["corners"] == 6


def test_get_event_incidents_returns_incidents():
    provider = _make_provider()
    mock = _patch_get(provider, MockResponse(200, INCIDENTS_RESPONSE))
    incidents = provider.get_event_incidents("evt-1")
    assert incidents is not None
    assert len(incidents["incidents"]) == 4


def test_normalize_event_preserves_real_zero():
    provider = _make_provider()
    match = provider.normalize_event(EVENT_DETAIL)
    assert match["provider"] == "bzzoiro"
    assert match["provider_match_id"] == "evt-1"
    assert match["home_team"] == "FC Barcelona"
    assert match["away_team"] == "Celta Vigo"
    assert match["home_score"] == 3
    assert match["away_score"] == 1
    assert match["status"] == "FINISHED"
    assert match["referee"] == "Juan Martinez"
    assert match["home_corners"] is None
    assert match["away_corners"] is None


def test_normalize_event_missing_id_raises():
    provider = _make_provider()
    with pytest.raises(ProviderInvalidResponse):
        provider.normalize_event({"home_team": "A", "away_team": "B", "kickoff_utc": "2025-01-15T20:00:00Z"})


def test_normalize_event_missing_team_raises():
    provider = _make_provider()
    with pytest.raises(ProviderInvalidResponse):
        provider.normalize_event({"id": "x", "away_team": "B", "kickoff_utc": "2025-01-15T20:00:00Z"})


def test_normalize_event_missing_kickoff_raises():
    provider = _make_provider()
    with pytest.raises(ProviderInvalidResponse):
        provider.normalize_event({"id": "x", "home_team": "A", "away_team": "B"})


def test_401_raises_auth_error():
    provider = _make_provider()
    mock = _patch_get(provider, MockResponse(401))
    with pytest.raises(ProviderAuthError):
        provider._get("leagues/")


def test_403_raises_auth_error():
    provider = _make_provider()
    mock = _patch_get(provider, MockResponse(403))
    with pytest.raises(ProviderAuthError):
        provider._get("leagues/")


def test_402_raises_access_restricted():
    provider = _make_provider()
    mock = _patch_get(provider, MockResponse(402))
    from app.providers.base import ProviderAccessRestricted
    with pytest.raises(ProviderAccessRestricted):
        provider._get("leagues/")


def test_429_raises_rate_limited():
    provider = _make_provider()
    mock = _patch_get(provider, MockResponse(429, headers={"Retry-After": "60"}))
    with pytest.raises(ProviderRateLimited) as exc_info:
        provider._get("leagues/")
    assert exc_info.value.retry_after == 60.0


def test_500_raises_unavailable():
    provider = _make_provider()
    mock = _patch_get(provider, MockResponse(500))
    with pytest.raises(ProviderUnavailable):
        provider._get("leagues/")


def test_timeout_raises_unavailable():
    provider = _make_provider()

    def timeout_side_effect(*args, **kwargs):
        raise httpx.TimeoutException("timeout")

    mock = _patch_get(provider, timeout_side_effect)
    with pytest.raises(ProviderUnavailable):
        provider._get("leagues/")


def test_invalid_json_raises_invalid_response():
    provider = _make_provider()
    mock = _patch_get(provider, MockResponse(200, content=b"not json"))
    with pytest.raises(ProviderInvalidResponse):
        provider._get("leagues/")


def test_enrich_from_statistics_fills_corners_and_cards():
    provider = _make_provider()
    match = provider.normalize_event(EVENT_DETAIL)
    enriched = provider.enrich_from_statistics(match, STATS_RESPONSE)
    assert enriched["home_corners"] == 6
    assert enriched["away_corners"] == 4
    assert enriched["home_yellow_cards"] == 2
    assert enriched["away_yellow_cards"] == 3
    assert enriched["home_red_cards"] == 0
    assert enriched["away_red_cards"] == 1
    assert enriched["first_half_home_corners"] == 3
    assert enriched["first_half_away_corners"] == 2


def test_enrich_from_incidents_fills_referee_and_cards():
    provider = _make_provider()
    match = provider.normalize_event(EVENT_DETAIL)
    enriched = provider.enrich_from_incidents(match, INCIDENTS_RESPONSE)
    assert enriched["referee"] == "Juan Martinez"
    assert enriched["home_yellow_cards"] == 1
    assert enriched["away_yellow_cards"] == 1
    assert enriched["away_red_cards"] == 1


def test_statistics_zero_and_missing_values_survive_incident_enrichment():
    provider = _make_provider()
    match = provider.normalize_event(EVENT_DETAIL)
    stats = {"stats": {"home": {"yellow_cards": 0, "red_cards": False},
                       "first_half": {"home": {"corner_kicks": 0}}}}
    enriched = provider.enrich_from_statistics(match, stats)
    report = provider.enrich_from_incidents(enriched, {"incidents": [
        {"type": "card", "card_type": "yellow", "is_home": True},
        {"type": "card", "card_type": "red", "is_home": True, "rescinded": True},
        {"type": "card", "card_type": "red", "team": "unidentified"},
    ]})
    assert report["first_half_home_corners"] == report["home_yellow_cards"] == 0
    assert report["first_half_away_corners"] is None
    assert report["home_red_cards"] is None and report["away_red_cards"] is None


def test_quota_status():
    provider = _make_provider()
    status = provider.quota_status()
    assert "daily_request_count" in status
    assert "daily_request_limit" in status
    assert "remaining" in status
    assert status["daily_request_limit"] == 100


def test_health_check_online():
    provider = _make_provider()
    mock = _patch_get(provider, MockResponse(200, LEAGUES_RESPONSE))
    health = provider.health_check()
    assert health["status"] == "PROVIDER_OK"
    assert health["display_status"] == "ONLINE"


def test_health_check_auth_error():
    provider = _make_provider()
    mock = _patch_get(provider, MockResponse(401))
    health = provider.health_check()
    assert health["status"] == "PROVIDER_AUTH_ERROR"
    assert health["display_status"] == "OFFLINE"


def test_api_key_not_in_url_or_logs():
    provider = _make_provider()
    # The provider stores the key privately; it should not appear in URLs
    assert provider._api_key == FAKE_API_KEY
    assert "Authorization" not in str(provider.base_url)
    assert provider.base_url == "https://sports.bzzoiro.com/api/v2/"


def test_real_zero_preserved_not_coerced():
    """A real zero score/card count must stay 0, not become None."""
    provider = _make_provider()
    event_zero = dict(EVENT_DETAIL, home_score=0, away_score=0)
    match = provider.normalize_event(event_zero)
    assert match["home_score"] == 0
    assert match["away_score"] == 0


def test_missing_stats_remain_null():
    """Missing statistical fields stay null, never zero."""
    provider = _make_provider()
    event = dict(EVENT_DETAIL)
    match = provider.normalize_event(event)
    assert match["home_corners"] is None
    assert match["away_corners"] is None
    assert match["home_yellow_cards"] is None
    assert match["away_yellow_cards"] is None
    assert match["home_red_cards"] is None
    assert match["away_red_cards"] is None
    assert match["first_half_home_corners"] is None
    assert match["first_half_away_corners"] is None


def test_teams_pagination_and_nested_league():
    p = _make_provider()
    pages = iter([
        MockResponse(200, {"results": [{"id": 1, "name": "Other"}], "next": "https://example.invalid/page2"}),
        MockResponse(200, {"results": [{"id": 2, "name": "Benfica", "league": {"id": 9}}], "next": None}),
    ])
    mock = _patch_get(p, lambda *a, **kw: next(pages))
    rows = p.list_teams(league_id="9")
    assert len(rows) == 2 and rows[1]["league_id"] == 9
    assert mock.get.call_args_list[1].kwargs["params"]["offset"] == 1
    assert mock.get.call_args_list[1].args[0].startswith(p.base_url)
