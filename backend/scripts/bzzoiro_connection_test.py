"""Real Bzzoiro API connection test.

Run in an environment with Python 3.11+ and the project dependencies installed.
This script makes real API calls to https://sports.bzzoiro.com/api/v2/ using
BZZOIRO_API_KEY from .env.

Usage:
    cd backend
    python -m scripts.bzzoiro_connection_test
"""
from __future__ import annotations

import json
import os
import sys
from datetime import date, datetime, timezone
from pathlib import Path

# Ensure the backend package is importable
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.config import get_settings
from app.providers.bzzoiro import BzzoiroProvider
from app.providers.base import ProviderAuthError, ProviderRateLimited, ProviderUnavailable

# Settings automatically load from .env via pydantic-settings
env_path = Path(__file__).resolve().parents[2] / ".env"
print(f"Env file: {env_path} (exists: {env_path.exists()})")

settings = get_settings()


def print_step(n: int, title: str) -> None:
    print(f"\n=== Step {n}: {title} ===")


def main() -> int:
    settings = get_settings()
    if not settings.bzzoiro_api_key:
        print("ERROR: BZZOIRO_API_KEY is not set in .env")
        return 1
    if not settings.bzzoiro_enabled:
        print("NOTE: BZZOIRO_ENABLED is false. The registry will refuse to create the provider.")
        print("      The provider can still be instantiated directly for testing.")

    api_key = settings.bzzoiro_api_key.get_secret_value()
    base_url = settings.bzzoiro_base_url or "https://sports.bzzoiro.com/api/v2/"

    print(f"Base URL: {base_url}")
    print(f"API key present: {'yes' if api_key else 'no'} (value not logged)")

    provider = BzzoiroProvider(
        base_url=base_url,
        api_key=api_key,
        timeout_seconds=settings.bzzoiro_timeout_seconds,
        daily_request_limit=settings.bzzoiro_daily_request_limit,
        cache_enabled=True,
    )

    try:
        # Step 1: Health check / leagues
        print_step(1, "Lig listesini getir (GET /leagues/)")
        try:
            leagues = provider.list_leagues()
            print(f"  Lig sayisi: {len(leagues)}")
            for lg in leagues[:10]:
                print(f"    - id={lg.get('id')} name={lg.get('name')} country={lg.get('country')} code={lg.get('code')}")
        except ProviderAuthError as exc:
            print(f"  AUTH ERROR: {exc}")
            return 1
        except ProviderUnavailable as exc:
            print(f"  UNAVAILABLE: {exc}")
            return 1

        # Step 2: Find La Liga
        print_step(2, "La Liga kimligini dogrula")
        # First try exact name match, then country+name contains
        la_liga = next((lg for lg in leagues if "la liga" in str(lg.get("name", "")).lower()), None)
        if la_liga is None:
            la_liga = next((lg for lg in leagues if "spain" in str(lg.get("country", "")).lower()
                            and "liga" in str(lg.get("name", "")).lower()), None)
        if la_liga is None:
            print("  La Liga bulunamadi. Ispan ligleri:")
            for lg in leagues:
                if "spain" in str(lg.get("country", "")).lower():
                    print(f"    - id={lg.get('id')} name={lg.get('name')}")
            return 1
        la_liga_id = str(la_liga["id"])
        print(f"  La Liga id: {la_liga_id} (name={la_liga.get('name')})")

        # Step 3: Discover seasons
        print_step(3, "Sezon kimliklerini kefet (2024-25, 2025-26, 2026-27)")
        try:
            seasons = provider.list_seasons(la_liga_id)
            print(f"  Sezon sayisi: {len(seasons)}")
            for s in seasons:
                print(f"    - id={s.get('id')} name={s.get('name')}")
            for target in ["2024-2025", "2025-2026", "2026-2027"]:
                # API uses short format like "LaLiga 24/25"
                short = target.replace("2024-2025", "24/25").replace("2025-2026", "25/26").replace("2026-2027", "26/27")
                found = next((s for s in seasons if short in str(s.get("name", ""))), None)
                print(f"  {target}: {'BULUNDU id=' + str(found.get('id')) if found else 'BULUNAMADI'}")
        except Exception as exc:
            print(f"  Sezons keşif hatasi: {exc}")
            return 1

        # Step 4: Find Barcelona and Celta Vigo
        print_step(4, "Takim kimliklerini dogrula (Barcelona, Celta Vigo)")
        try:
            teams = provider.list_teams(league_id=la_liga_id)
            print(f"  Takim sayisi: {len(teams)}")
            barca = next((t for t in teams if "barcelona" in str(t.get("name", "")).lower()), None)
            celta = next((t for t in teams if "celta" in str(t.get("name", "")).lower()), None)
            print(f"  Barcelona: {barca}")
            print(f"  Celta Vigo: {celta}")
        except Exception as exc:
            print(f"  Takım keşif hatası: {exc}")

        # Step 5: Get finished matches for La Liga 2025-26
        print_step(5, "Tamamlanmis mac listesini getir (GET /events/, status=finished)")
        try:
            events_page1 = provider.list_events(
                league_id=la_liga_id, season_id=seasons[1]["id"] if len(seasons) > 1 else None,
                status="finished", date_from=date(2025, 8, 1), date_to=date(2025, 12, 31),
                limit=200, offset=0,
            )
            print(f"  Toplam mac sayisi (count): {events_page1.get('count')}")
            print(f"  Sayfa 1 mac sayisi: {len(events_page1.get('results', []))}")
            print(f"  Next URL: {events_page1.get('next')}")
            for ev in events_page1.get("results", [])[:5]:
                print(f"    - {ev.get('id')} {ev.get('home_team')} vs {ev.get('away_team')} "
                      f"{ev.get('home_score')}-{ev.get('away_score')} {ev.get('kickoff_utc')}")
        except IndexError:
            print("  Sezon bulunamadi, mac cagirisi atlaniyor.")
        except Exception as exc:
            print(f"  Mac listeleme hatasi: {exc}")
            return 1

        # Step 6: Call stats endpoint for a real match
        print_step(6, "Bir gercek macin stats endpoint'ini cagir")
        results = events_page1.get("results", [])
        if results:
            first_event = results[0]
            event_id = str(first_event.get("id"))
            print(f"  Mac ID: {event_id} ({first_event.get('home_team')} vs {first_event.get('away_team')})")
            try:
                stats = provider.get_event_statistics(event_id)
                print(f"  Stats yanıt alindi: {json.dumps(stats, ensure_ascii=False)[:500]}")
            except Exception as exc:
                print(f"  Stats hatasi: {exc}")
            try:
                incidents = provider.get_event_incidents(event_id)
                print(f"  Incidents yanıt alindi: {json.dumps(incidents, ensure_ascii=False)[:500]}")
            except Exception as exc:
                print(f"  Incidents hatasi: {exc}")

        # Step 7: Quota status
        print_step(7, "Kota durumunu raporla")
        quota = provider.quota_status()
        print(json.dumps(quota, ensure_ascii=False, indent=2))

        # Step 8: Health check
        print_step(8, "Saglik kontrolu")
        health = provider.health_check()
        print(json.dumps(health, ensure_ascii=False, indent=2))

        print("\n=== TUM ADIMLAR TAMAMLANDI ===")
        return 0

    finally:
        provider.close()


if __name__ == "__main__":
    raise SystemExit(main())
