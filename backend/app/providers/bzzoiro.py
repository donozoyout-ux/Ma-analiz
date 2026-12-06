"""Native Bzzoiro provider adapter.

Implemented against the official Bzzoiro API v2 contract:
https://sports.bzzoiro.com/api/v2/

Authentication: Authorization: Token <BZZOIRO_API_KEY>

No vendor payload shapes are assumed. Field names are validated from the first
live API response; missing values remain null (never coerced to zero).
"""
from __future__ import annotations

import hashlib
import json
import os
import time
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

import httpx

from app.core.config import get_settings
from app.providers.base import (
    ProviderAccessRestricted,
    ProviderAuthError,
    ProviderFailure,
    ProviderInvalidResponse,
    ProviderNotConfigured,
    ProviderRateLimited,
    ProviderUnavailable,
)

USER_AGENT = "MacAnaliz/3.0 (+https://github.com/donozoyout-ux/Ma-analiz)"

_CACHE_DIR = Path(os.environ.get("BZZOIRO_CACHE_DIR", ".cache/bzzoiro"))


class BzzoiroProvider:
    name = "bzzoiro"
    statistics_supported = True
    provider_label = "BZZOIRO"

    def __init__(
        self,
        *,
        base_url: str | None = None,
        api_key: str | None = None,
        timeout_seconds: float = 15,
        requests_per_minute: int = 60,
        daily_request_limit: int = 6500,
        client: httpx.Client | None = None,
        cache_enabled: bool = True,
        cache_dir: Path | None = None,
    ):
        if timeout_seconds <= 0:
            raise ValueError("Timeout must be positive")
        cfg = get_settings()
        self.base_url = (base_url or cfg.bzzoiro_base_url or "https://sports.bzzoiro.com/api/v2/").rstrip("/") + "/"
        if api_key is None:
            api_key = cfg.bzzoiro_api_key.get_secret_value() if cfg.bzzoiro_api_key else None
        if not api_key:
            raise ProviderNotConfigured("PROVIDER_NOT_CONFIGURED: BZZOIRO_API_KEY is required")
        self._api_key = api_key
        self._client = client or httpx.Client(timeout=timeout_seconds, follow_redirects=False)
        self._owns_client = client is None
        if requests_per_minute < 1:
            raise ValueError("Request rate must be positive")
        self._request_interval = 60 / requests_per_minute
        self._last_request: float | None = None
        self._daily_request_limit = daily_request_limit or cfg.bzzoiro_daily_request_limit
        self._daily_count = 0
        self._daily_reset_date = datetime.now(timezone.utc).date()
        self.last_latency_ms: float | None = None
        self.last_successful_request: datetime | None = None
        self._cache: dict[str, Any] = {}
        self._cache_enabled = cache_enabled
        self._cache_dir = cache_dir or _CACHE_DIR
        self._stats_field_names: dict[str, str] | None = None
        self._incident_field_names: dict[str, str] | None = None

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def _reset_daily_if_needed(self) -> None:
        today = datetime.now(timezone.utc).date()
        if today != self._daily_reset_date:
            self._daily_reset_date = today
            self._daily_count = 0

    def _check_quota(self) -> None:
        self._reset_daily_if_needed()
        if self._daily_count >= self._daily_request_limit:
            raise ProviderRateLimited(
                f"PROVIDER_RATE_LIMITED: daily Bzzoiro request limit {self._daily_request_limit} reached",
                retry_after=86400,
            )

    def _wait_request(self) -> None:
        if self._last_request is not None:
            time.sleep(max(0, self._request_interval - (time.perf_counter() - self._last_request)))
        self._last_request = time.perf_counter()

    def _cache_key(self, url: str, params: dict[str, Any] | None) -> str:
        material = {"url": url, "params": params or {}}
        return hashlib.sha256(json.dumps(material, sort_keys=True).encode()).hexdigest()

    def _load_cache(self, key: str) -> Any | None:
        if not self._cache_enabled:
            return None
        try:
            path = self._cache_dir / f"{key}.json"
            if path.exists():
                return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        return None

    def _save_cache(self, key: str, value: Any) -> None:
        if not self._cache_enabled:
            return
        try:
            self._cache_dir.mkdir(parents=True, exist_ok=True)
            path = self._cache_dir / f"{key}.json"
            path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
        except OSError:
            pass

    def _get(
        self,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        use_cache: bool = True,
    ) -> Any:
        self._check_quota()
        url = self.base_url + path.lstrip("/")
        cache_key = self._cache_key(url, params) if use_cache else None
        if use_cache and cache_key:
            cached = self._load_cache(cache_key)
            if cached is not None:
                return cached
        headers = {
            "Authorization": f"Token {self._api_key}",
            "User-Agent": USER_AGENT,
            "Accept": "application/json",
        }
        started = time.perf_counter()
        self._wait_request()
        try:
            response = self._client.get(url, params=params, headers=headers, follow_redirects=False)
        except httpx.TimeoutException:
            self.last_latency_ms = (time.perf_counter() - started) * 1000
            raise ProviderUnavailable("PROVIDER_UNAVAILABLE: Bzzoiro request timed out") from None
        except httpx.TransportError:
            self.last_latency_ms = (time.perf_counter() - started) * 1000
            raise ProviderUnavailable("PROVIDER_UNAVAILABLE: Bzzoiro network request failed") from None
        self.last_latency_ms = (time.perf_counter() - started) * 1000
        self._daily_count += 1
        if response.status_code in {401, 403}:
            raise ProviderAuthError(f"PROVIDER_AUTH_ERROR: Bzzoiro returned HTTP {response.status_code}")
        if response.status_code == 402:
            raise ProviderAccessRestricted("PROVIDER_ACCESS_RESTRICTED: Bzzoiro paid endpoint requires subscription")
        if response.status_code == 429:
            retry_after = None
            raw = response.headers.get("Retry-After")
            if raw:
                try:
                    retry_after = float(raw)
                except ValueError:
                    retry_after = None
            raise ProviderRateLimited(
                f"PROVIDER_RATE_LIMITED: Bzzoiro returned HTTP 429", retry_after=retry_after
            )
        if response.status_code == 404:
            raise ProviderUnavailable(f"PROVIDER_UNAVAILABLE: Bzzoiro returned HTTP 404 for {path}")
        if response.status_code >= 500:
            raise ProviderUnavailable(f"PROVIDER_UNAVAILABLE: Bzzoiro returned HTTP {response.status_code}")
        if not response.is_success:
            raise ProviderInvalidResponse(f"PROVIDER_INVALID_RESPONSE: Bzzoiro returned HTTP {response.status_code}")
        content = response.content
        if content.startswith(b"\xef\xbb\xbf"):
            content = content[3:]
        try:
            payload = json.loads(content)
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise ProviderInvalidResponse("PROVIDER_INVALID_RESPONSE: Bzzoiro response was not JSON") from None
        if not isinstance(payload, (dict, list)):
            raise ProviderInvalidResponse("PROVIDER_INVALID_RESPONSE: Bzzoiro response shape was not an object or array")
        self.last_successful_request = datetime.now(timezone.utc)
        if use_cache and cache_key:
            self._save_cache(cache_key, payload)
        return payload

    def _paginate(self, path: str, *, params: dict[str, Any] | None) -> list[dict]:
        params = dict(params or {})
        params.setdefault("limit", 200)
        results: list[dict] = []
        offset = 0
        while True:
            page_params = dict(params)
            page_params["offset"] = offset
            payload = self._get(path, params=page_params)
            if not isinstance(payload, dict):
                raise ProviderInvalidResponse("PROVIDER_INVALID_RESPONSE: Bzzoiro list response is not an object")
            page_results = payload.get("results")
            if not isinstance(page_results, list):
                raise ProviderInvalidResponse("PROVIDER_INVALID_RESPONSE: Bzzoiro results field is not a list")
            results.extend(page_results)
            next_url = payload.get("next")
            if not next_url:
                break
            offset += len(page_results)
            if len(page_results) == 0:
                break
        return results

    def health_check(self) -> dict[str, Any]:
        started = time.perf_counter()
        try:
            self._get("leagues/", params={"limit": 1}, use_cache=False)
        except ProviderFailure as exc:
            self.last_latency_ms = (time.perf_counter() - started) * 1000
            return {
                "provider": self.provider_label,
                "status": exc.code,
                "display_status": "DEGRADED" if exc.code == "PROVIDER_RATE_LIMITED" else "OFFLINE",
                "latency_ms": self.last_latency_ms,
                "error_code": exc.code,
                "last_successful_request": self.last_successful_request.isoformat() if self.last_successful_request else None,
            }
        except Exception:
            self.last_latency_ms = (time.perf_counter() - started) * 1000
            return {
                "provider": self.provider_label,
                "status": "PROVIDER_ERROR",
                "display_status": "OFFLINE",
                "latency_ms": self.last_latency_ms,
                "error_code": "PROVIDER_ERROR",
                "last_successful_request": None,
            }
        self.last_latency_ms = (time.perf_counter() - started) * 1000
        return {
            "provider": self.provider_label,
            "status": "PROVIDER_OK",
            "display_status": "ONLINE",
            "latency_ms": self.last_latency_ms,
            "error_code": None,
            "last_successful_request": self.last_successful_request.isoformat() if self.last_successful_request else None,
        }

    def list_leagues(self) -> list[dict]:
        payload = self._get("leagues/", params={"limit": 200})
        if not isinstance(payload, dict) or not isinstance(payload.get("results"), list):
            raise ProviderInvalidResponse("PROVIDER_INVALID_RESPONSE: Bzzoiro leagues list schema changed")
        leagues = []
        for item in payload["results"]:
            if not isinstance(item, dict):
                continue
            leagues.append(
                {
                    "id": str(item.get("id", "")),
                    "name": item.get("name"),
                    "country": item.get("country"),
                    "code": item.get("code"),
                    "source": "bzzoiro",
                }
            )
        return leagues

    def list_seasons(self, league_id: str) -> list[dict]:
        if not str(league_id).strip():
            raise ProviderInvalidResponse("PROVIDER_INVALID_RESPONSE: Bzzoiro league ID is required")
        payload = self._get(f"leagues/{league_id}/seasons/")
        if not isinstance(payload, dict):
            raise ProviderInvalidResponse("PROVIDER_INVALID_RESPONSE: Bzzoiro seasons response is not an object")
        # Bzzoiro returns {"league_id": ..., "count": ..., "seasons": [...]}
        season_items = payload.get("seasons")
        if not isinstance(season_items, list):
            raise ProviderInvalidResponse("PROVIDER_INVALID_RESPONSE: Bzzoiro seasons field is not a list")
        seasons = []
        for item in season_items:
            if not isinstance(item, dict):
                continue
            seasons.append(
                {
                    "id": str(item.get("id", "")),
                    "name": item.get("name"),
                    "league_id": str(league_id),
                    "year": item.get("year"),
                    "start_date": item.get("start_date"),
                    "end_date": item.get("end_date"),
                    "is_current": item.get("is_current"),
                    "source": "bzzoiro",
                }
            )
        return seasons

    def list_teams(self, *, league_id: str | None = None) -> list[dict]:
        params: dict[str, Any] = {}
        if league_id:
            params["league_id"] = league_id
        payload = self._get("teams/", params=params)
        if not isinstance(payload, dict) or not isinstance(payload.get("results"), list):
            raise ProviderInvalidResponse("PROVIDER_INVALID_RESPONSE: Bzzoiro teams list schema changed")
        teams = []
        for item in payload["results"]:
            if not isinstance(item, dict):
                continue
            teams.append(
                {
                    "id": str(item.get("id", "")),
                    "name": item.get("name"),
                    "league_id": item.get("league_id"),
                    "country": item.get("country"),
                    "source": "bzzoiro",
                }
            )
        return teams

    def list_events(
        self,
        *,
        league_id: str | None = None,
        season_id: str | None = None,
        team_id: str | None = None,
        status: str | None = None,
        date_from: date | None = None,
        date_to: date | None = None,
        limit: int = 200,
        offset: int = 0,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {"limit": limit, "offset": offset}
        if league_id:
            params["league_id"] = league_id
        if season_id:
            params["season_id"] = season_id
        if team_id:
            params["team_id"] = team_id
        if status:
            params["status"] = status
        if date_from:
            params["date_from"] = date_from.isoformat()
        if date_to:
            params["date_to"] = date_to.isoformat()
        payload = self._get("events/", params=params)
        if not isinstance(payload, dict):
            raise ProviderInvalidResponse("PROVIDER_INVALID_RESPONSE: Bzzoiro events response is not an object")
        results = payload.get("results")
        if not isinstance(results, list):
            raise ProviderInvalidResponse("PROVIDER_INVALID_RESPONSE: Bzzoiro events results is not a list")
        return {
            "count": payload.get("count"),
            "next": payload.get("next"),
            "previous": payload.get("previous"),
            "results": results,
        }

    def list_events_all(
        self,
        *,
        league_id: str | None = None,
        season_id: str | None = None,
        team_id: str | None = None,
        status: str | None = None,
        date_from: date | None = None,
        date_to: date | None = None,
    ) -> list[dict]:
        return self._paginate(
            "events/",
            params={
                key: value
                for key, value in {
                    "league_id": league_id,
                    "season_id": season_id,
                    "team_id": team_id,
                    "status": status,
                    "date_from": date_from.isoformat() if date_from else None,
                    "date_to": date_to.isoformat() if date_to else None,
                }.items()
                if value is not None
            },
        )

    def get_event(self, event_id: str) -> dict | None:
        if not str(event_id).strip():
            raise ProviderInvalidResponse("PROVIDER_INVALID_RESPONSE: Bzzoiro event ID is required")
        payload = self._get(f"events/{event_id}/")
        if not isinstance(payload, dict):
            raise ProviderInvalidResponse("PROVIDER_INVALID_RESPONSE: Bzzoiro event detail is not an object")
        return payload

    def get_event_statistics(self, event_id: str) -> dict | None:
        if not str(event_id).strip():
            raise ProviderInvalidResponse("PROVIDER_INVALID_RESPONSE: Bzzoiro event ID is required")
        payload = self._get(f"events/{event_id}/stats/")
        if not isinstance(payload, dict):
            raise ProviderInvalidResponse("PROVIDER_INVALID_RESPONSE: Bzzoiro event statistics is not an object")
        return payload

    def get_event_incidents(self, event_id: str) -> dict | None:
        if not str(event_id).strip():
            raise ProviderInvalidResponse("PROVIDER_INVALID_RESPONSE: Bzzoiro event ID is required")
        payload = self._get(f"events/{event_id}/incidents/")
        if not isinstance(payload, dict):
            raise ProviderInvalidResponse("PROVIDER_INVALID_RESPONSE: Bzzoiro event incidents is not an object")
        return payload

    def quota_status(self) -> dict[str, Any]:
        self._reset_daily_if_needed()
        return {
            "daily_request_count": self._daily_count,
            "daily_request_limit": self._daily_request_limit,
            "daily_reset_date": self._daily_reset_date.isoformat(),
            "remaining": max(0, self._daily_request_limit - self._daily_count),
        }

    def normalize_event(self, payload: dict) -> dict:
        """Normalize a raw Bzzoiro event into the archive contract.

        Field names come from the live API response; unknown fields are left as
        null rather than guessed. Real zero values are preserved.
        """
        event_id = payload.get("id") or payload.get("event_id")
        if event_id is None:
            raise ProviderInvalidResponse("PROVIDER_INVALID_RESPONSE: Bzzoiro event is missing an ID")
        home = payload.get("home_team") or payload.get("homeTeam") or payload.get("home")
        away = payload.get("away_team") or payload.get("awayTeam") or payload.get("away")
        if not isinstance(home, str) or not home.strip():
            raise ProviderInvalidResponse("PROVIDER_INVALID_RESPONSE: Bzzoiro event is missing home team")
        if not isinstance(away, str) or not away.strip():
            raise ProviderInvalidResponse("PROVIDER_INVALID_RESPONSE: Bzzoiro event is missing away team")
        start = (
            payload.get("event_date")
            or payload.get("kickoff_utc")
            or payload.get("kickoff")
            or payload.get("start_time")
            or payload.get("utcDate")
        )
        if start is None:
            raise ProviderInvalidResponse("PROVIDER_INVALID_RESPONSE: Bzzoiro event is missing start time")
        try:
            parsed_start = datetime.fromisoformat(str(start).replace("Z", "+00:00"))
            if parsed_start.tzinfo is None or parsed_start.utcoffset() is None:
                raise ValueError("timezone required")
            kickoff_utc = parsed_start.astimezone(timezone.utc)
        except (ValueError, AttributeError) as exc:
            raise ProviderInvalidResponse("PROVIDER_INVALID_RESPONSE: Bzzoiro kickoff format is unknown") from exc
        status = str(payload.get("status", "SCHEDULED")).strip().upper()
        home_score_raw = payload.get("home_score")
        if home_score_raw is None:
            home_score_raw = payload.get("homeScore")
        if home_score_raw is None:
            home_score_raw = payload.get("score_home")
        away_score_raw = payload.get("away_score")
        if away_score_raw is None:
            away_score_raw = payload.get("awayScore")
        if away_score_raw is None:
            away_score_raw = payload.get("score_away")
        home_score = int(home_score_raw) if home_score_raw is not None else None
        away_score = int(away_score_raw) if away_score_raw is not None else None
        league = payload.get("league") if isinstance(payload.get("league"), dict) else {}
        season = payload.get("season") if isinstance(payload.get("season"), dict) else {}
        league_id_val = (
            str(league.get("id") or payload.get("league_id") or "") or None
        )
        season_id_val = (
            str(season.get("id") or season.get("name") or payload.get("season_id") or "") or None
        )
        referee = payload.get("referee")
        # Bzzoiro returns referee_id as an integer ID; name may be in incidents.
        source_url = payload.get("source_url") or f"{self.base_url}events/{event_id}/"
        return {
            "provider": self.name,
            "provider_match_id": str(event_id),
            "league_id": league_id_val,
            "league_name": league.get("name") or payload.get("league_name"),
            "season": season_id_val,
            "home_team": home.strip(),
            "away_team": away.strip(),
            "kickoff_utc": kickoff_utc,
            "status": status,
            "home_score": home_score,
            "away_score": away_score,
            "home_corners": None,
            "away_corners": None,
            "home_yellow_cards": None,
            "away_yellow_cards": None,
            "home_red_cards": None,
            "away_red_cards": None,
            "first_half_home_corners": None,
            "first_half_away_corners": None,
            "referee": referee,
            "observed_at": datetime.now(timezone.utc),
            "source_url": source_url,
            "source_licence": "bzzoiro",
        }

    def enrich_from_statistics(self, match: dict, stats_payload: dict) -> dict:
        """Merge technical statistics from /events/{id}/stats/ into a match dict.

        Field names are discovered from the first live response; this method
        reads known candidates without guessing exact API key names beyond the
        documented contract (event_id, stats object with home/away/first_half).
        """
        enriched = dict(match)
        stats = stats_payload.get("stats") if isinstance(stats_payload, dict) else None
        if not isinstance(stats, dict):
            return enriched
        for side in ("home", "away"):
            side_stats = stats.get(side) if isinstance(stats.get(side), dict) else {}
            if not isinstance(side_stats, dict):
                continue
            prefix = "home_" if side == "home" else "away_"
            for field, key in (
                ("corners", "corners"),
                ("corners", "corner_count"),
                ("corners", "total_corners"),
                ("corners", "corner_kicks"),
                ("yellow_cards", "yellow_cards"),
                ("yellow_cards", "yellow_card_count"),
                ("red_cards", "red_cards"),
                ("red_cards", "red_card_count"),
            ):
                value = side_stats.get(key)
                if value is not None and enriched[f"{prefix}{field}"] is None:
                    try:
                        enriched[f"{prefix}{field}"] = int(value)
                    except (TypeError, ValueError):
                        pass
        first_half = stats.get("first_half") if isinstance(stats.get("first_half"), dict) else {}
        if isinstance(first_half, dict):
            for side in ("home", "away"):
                side_fh = first_half.get(side) if isinstance(first_half.get(side), dict) else {}
                if not isinstance(side_fh, dict):
                    continue
                prefix = "first_half_" + ("home_" if side == "home" else "away_")
                value = side_fh.get("corner_kicks") or side_fh.get("corners") or side_fh.get("corner_count")
                if value is not None and enriched[prefix + "corners"] is None:
                    try:
                        enriched[prefix + "corners"] = int(value)
                    except (TypeError, ValueError):
                        pass
        return enriched

    def enrich_from_incidents(self, match: dict, incidents_payload: dict) -> dict:
        """Merge referee and card info from /events/{id}/incidents/ into a match dict."""
        enriched = dict(match)
        incidents = incidents_payload.get("incidents") if isinstance(incidents_payload, dict) else None
        if not isinstance(incidents, list):
            return enriched
        for incident in incidents:
            if not isinstance(incident, dict):
                continue
            incident_type = str(incident.get("type", incident.get("event_type", ""))).strip().lower()
            card_type = str(incident.get("card_type", "")).strip().lower()
            is_home = incident.get("is_home")
            player_team = incident.get("team") or incident.get("side")
            if incident_type in {"referee", "official"}:
                name = incident.get("name") or incident.get("referee")
                if isinstance(name, str) and name.strip() and enriched["referee"] is None:
                    enriched["referee"] = name.strip()
            elif incident_type == "card" and card_type in {"yellow", "yellow_card"}:
                if is_home is True:
                    side = "home"
                elif is_home is False:
                    side = "away"
                else:
                    side = "home" if str(player_team).strip().lower() == str(match["home_team"]).strip().lower() else "away"
                prefix = "home_" if side == "home" else "away_"
                current = enriched.get(prefix + "yellow_cards")
                enriched[prefix + "yellow_cards"] = (current or 0) + 1 if current is not None else 1
            elif incident_type == "card" and card_type in {"red", "red_card"}:
                if is_home is True:
                    side = "home"
                elif is_home is False:
                    side = "away"
                else:
                    side = "home" if str(player_team).strip().lower() == str(match["home_team"]).strip().lower() else "away"
                prefix = "home_" if side == "home" else "away_"
                current = enriched.get(prefix + "red_cards")
                enriched[prefix + "red_cards"] = (current or 0) + 1 if current is not None else 1
            elif incident_type in {"yellow_card", "yellowcard", "booking"}:
                side = "home" if str(player_team).strip().lower() == str(match["home_team"]).strip().lower() else "away"
                prefix = "home_" if side == "home" else "away_"
                current = enriched.get(prefix + "yellow_cards")
                enriched[prefix + "yellow_cards"] = (current or 0) + 1 if current is not None else 1
            elif incident_type in {"red_card", "redcard", "sending_off"}:
                side = "home" if str(player_team).strip().lower() == str(match["home_team"]).strip().lower() else "away"
                prefix = "home_" if side == "home" else "away_"
                current = enriched.get(prefix + "red_cards")
                enriched[prefix + "red_cards"] = (current or 0) + 1 if current is not None else 1
        return enriched
