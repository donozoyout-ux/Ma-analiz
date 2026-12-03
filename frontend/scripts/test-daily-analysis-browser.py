"""Chromium bulletin-to-analysis smoke against the built Next.js app and an API fixture."""
from datetime import date
import os
from pathlib import Path
import subprocess
import time
from urllib.parse import parse_qs, urlsplit
from urllib.request import urlopen

from playwright.sync_api import sync_playwright, expect

ROOT = Path(__file__).resolve().parents[1]
BASE = "http://127.0.0.1:3107"
DAY = date(2026, 11, 25).isoformat()
LEAGUE, SEASON = "de.bl1", "2026-2027"
HOME, AWAY = "FC Bayern München", "Borussia Dortmund"
MATCH = "75bcb35e-b250-4dae-8e4b-4b1df22ad42d"


def team(name):
    empty = {"matches": 0, "first_date": None, "last_date": None}
    return {"team": name, "form": empty, "home": empty, "away": empty, "goal_trends": empty,
            "windows": {str(size): empty for size in (5, 10, 20)},
            "coverage": {"eligible": 0, "used": 0, "unscored": 2, "unproven": 0, "requested": 10}}


def exercise(browser, width, delivery):
    context = browser.new_context(
        viewport={"width": width, "height": 844}, is_mobile=width == 390, has_touch=width == 390,
    )
    page = context.new_page()
    comparison_requests, season_catalog = [], []
    def intercept(route):
        request = urlsplit(route.request.url)
        if request.path.endswith("/daily-fixtures"):
            route.fulfill(json={
                "day": DAY, "season": SEASON, "failures": [], "blocked_leagues": [],
                "matches": [{"id": MATCH, "league_id": LEAGUE, "league_name": "Bundesliga",
                             "home_team": HOME, "away_team": AWAY, "date": DAY, "status": "FIXTURE_ONLY",
                             "kickoff_time": None, "score": None, "verification": "SOURCE_REPORTED"}],
            })
        elif request.path.endswith("/daily-match"):
            comparison_requests.append(parse_qs(request.query))
            route.fulfill(json={
                "analysis_delivery": delivery, "model_version": "advanced-descriptive-v1",
                "source_evidence": {"fixture_revision": "abcdef0123456789", "input_revisions": ["abcdef0123456789"]},
                "status": "INSUFFICIENT_DATA", "assessment": None, "mode": "historical",
                "cutoff": f"{DAY}T00:00:00+03:00", "generated_at": f"{DAY}T06:00:00+03:00",
                "teams": [team(HOME), team(AWAY)],
            })
        elif request.path.endswith("/analysis/r2/teams"):
            season_catalog.append(request.path)
            route.fulfill(json={"teams": [HOME, AWAY], "fixtures": []})
        else:
            route.fulfill(status=503, json={"detail": "OFFLINE_SMOKE"})
    page.route("**/api/v1/**", intercept)
    try:
        page.goto(f"{BASE}/analysis?day={DAY}")
        bulletin = page.get_by_role("region", name="Yedi lig günlük R2 fikstürü")
        expect(bulletin.get_by_text(f"{HOME} – {AWAY}")).to_be_visible()
        catalog_before = len(season_catalog)
        bulletin.get_by_role("link", name="Analiz Et").click()
        expect(page.get_by_role("heading", name="Gelişmiş maç analizi")).to_be_visible()
        expect(page.get_by_role("combobox", name="Lig", exact=True)).to_have_value(LEAGUE)
        expect(page.get_by_role("combobox", name="Sezon", exact=True)).to_have_value(SEASON)
        expect(page.get_by_role("combobox", name="Ev sahibi", exact=True)).to_have_value(HOME)
        expect(page.get_by_role("combobox", name="Deplasman", exact=True)).to_have_value(AWAY)
        expect(page.get_by_text("Hazır arşiv analizi" if delivery == "SNAPSHOT" else "İstek üzerine hesaplandı",
                                exact=False)).to_be_visible()
        expect(page.get_by_text("Fikstür sürümü abcdef012345", exact=False)).to_be_visible()
        expect(page.get_by_text(f"{HOME} n=0", exact=False)).to_be_visible()
        for size in (5, 10, 20):
            assert page.locator(f'[data-form-window="{size}"]').count() == 2
        expected = {"league": [LEAGUE], "season": [SEASON], "day": [DAY], "home_team": [HOME],
                    "away_team": [AWAY], "match_id": [MATCH], "include_technical": ["true"]}
        assert comparison_requests and all(request == expected for request in comparison_requests)
        assert len(season_catalog) == catalog_before
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
        print(f"Chromium {width}px {delivery} PASS")
    finally:
        context.close()


def main():
    with subprocess.Popen(
        ["node", str(ROOT / ".next/standalone/server.js")], cwd=ROOT,
        env={**os.environ, "HOSTNAME": "127.0.0.1", "PORT": "3107"},
    ) as server:
        try:
            for _ in range(100):
                if server.poll() is not None:
                    raise RuntimeError("Next.js server exited")
                try:
                    with urlopen(f"{BASE}/analysis", timeout=2) as response:
                        if response.status == 200:
                            break
                except OSError:
                    time.sleep(.2)
            else:
                raise RuntimeError("Next.js server did not become ready")
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch()
                try:
                    for width in (390, 1440):
                        for delivery in ("SNAPSHOT", "COMPUTED"):
                            exercise(browser, width, delivery)
                finally:
                    browser.close()
        finally:
            server.terminate()


if __name__ == "__main__":
    main()
