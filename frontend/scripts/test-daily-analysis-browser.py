"""Chromium bulletin-to-analysis smoke against the built Next.js app and an API fixture."""
from datetime import date, datetime, timezone
import json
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
                "ai_commentary": {"model": "test-model", "sections": {"summary": [
                    {"evidence_id": "test-form", "text": "Sentetik istatistiksel yorum"}
                ]}} if delivery == "SNAPSHOT" else None,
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
        assert urlsplit(page.url).path == f"/matches/{MATCH}"
        commentary = page.get_by_role("article", name="İstatistiksel AI yorumu")
        if delivery == "SNAPSHOT":
            expect(commentary.get_by_text("Sentetik istatistiksel yorum")).to_be_visible()
        else:
            expect(commentary).to_have_count(0)
            expect(page.get_by_text("Bu maç için arşivlenmiş AI yorumu bulunamadı.", exact=False)).to_be_visible()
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
                    "away_team": [AWAY], "match_id": [MATCH], "include_technical": ["true"], "include_commentary": ["true"]}
        assert comparison_requests and all(request == expected for request in comparison_requests)
        expect(page.get_by_role("combobox", name="Ev sahibi", exact=True)).to_be_enabled()
        expect(page.get_by_role("combobox", name="Deplasman", exact=True)).to_be_enabled()
        expect(page.get_by_role("button", name="Analiz et", exact=True)).to_be_enabled()
        assert len(season_catalog) > catalog_before
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
        print(f"Chromium {width}px {delivery} PASS")
    finally:
        context.close()


def exercise_home(browser, width, *, empty):
    context = browser.new_context(viewport={"width": width, "height": 844},
                                  is_mobile=width == 390, has_touch=width == 390)
    page = context.new_page()
    requests = []
    item = {"match_id": MATCH, "day": DAY, "league": LEAGUE, "season": SEASON,
            "league_name": "Bundesliga", "home_team": HOME, "away_team": AWAY,
            "kickoff": f"{DAY}T20:30:00+03:00", "model_version": "fixture-poisson",
            "source_revision": "abcdef0123456789", "status": "CALIBRATED", "risk": "MODEL_UNCERTAINTY",
            "publication_status": "PUBLISHED", "publication_receipt": "fixture-receipt",
            "coverage": {"league": 120, "home": 10, "away": 10},
            "markets": {"1X2": {"selection": "1", "probability": .55}},
            "ai": {"status": "AVAILABLE", "sections": {"summary": [
                {"evidence_id": "home_venue", "text": "Ev sahibi iç sahada puan kazandı."}]}}}
    statistical = {**item, "match_id": "fixture-analysis", "home_team": "Örnek takım",
                   "status": "MODEL_NOT_CALIBRATED", "risk": "LIMITED_DATA",
                   "publication_status": "UNPUBLISHED", "publication_receipt": None,
                   "markets": {}, "ai": {"status": "AI_UNAVAILABLE"}}

    def intercept(route):
        path = urlsplit(route.request.url).path
        requests.append(path)
        if path == "/api/v1/predictions/daily":
            route.fulfill(json={"status": "NO_ELIGIBLE_FIXTURES" if empty else "AVAILABLE",
                                "ai_configured": not empty, "published": [] if empty else [item],
                                "statistical": [] if empty else [statistical]})
        elif path == "/api/v1/matches":
            route.fulfill(json=[])
        else:
            route.fulfill(status=503, json={"detail": "OFFLINE_SMOKE"})
    page.route("**/api/v1/**", intercept)
    try:
        page.goto(BASE)
        tab = page.get_by_role("tab", name="AI Tahminleri", exact=False)
        expect(tab).to_have_attribute("aria-selected", "true")
        panel = page.get_by_role("tabpanel", name="AI Tahminleri", exact=False)
        if empty:
            expect(panel.get_by_text("Bugün uygun maç yok.")).to_be_visible()
            expect(panel.get_by_text("AI sağlayıcısı kullanılamıyor.")).to_be_visible()
            assert panel.locator("article").count() == 0
        else:
            published = panel.get_by_role("region", name="Yayımlanmış tahminler")
            provisional = panel.get_by_role("region", name="İstatistiksel analizler")
            expect(published.get_by_text(f"{HOME} — {AWAY}")).to_be_visible()
            expect(published.get_by_text("model olasılığı", exact=False)).to_be_visible()
            expect(published.get_by_text("Ev sahibi iç sahada puan kazandı.")).to_be_visible()
            expect(provisional.get_by_text("Model pazar eşiklerini geçmedi.")).to_be_visible()
            expect(provisional.get_by_text("model olasılığı", exact=False)).to_have_count(0)
            href = published.get_by_role("link", name="Detaylı Analiz").get_attribute("href")
            assert parse_qs(urlsplit(href).query)["match_id"] == [MATCH]
            assert published.bounding_box()["y"] < provisional.bounding_box()["y"]
        assert "/api/v1/predictions/daily" in requests
        assert "/api/v1/predictions" not in requests
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
        print(f"Chromium {width}px daily prediction {'EMPTY' if empty else 'CARDS'} PASS")
    finally:
        context.close()


def exercise_bulletin(browser, width):
    context = browser.new_context(viewport={"width": width, "height": 844},
                                  is_mobile=width == 390, has_touch=width == 390)
    page = context.new_page()
    page.clock.set_fixed_time(datetime(2025, 1, 15, 9, tzinfo=timezone.utc))
    page.emulate_media(reduced_motion="reduce")
    if width == 1920:
        page.add_init_script("""
            const timeout = AbortSignal.timeout.bind(AbortSignal);
            AbortSignal.timeout = ms => timeout(Math.min(ms, 450));
        """)
    day = "2025-01-15"
    base = {"league_id": LEAGUE, "league_name": "Bundesliga", "date": day, "away_team": "Test Deplasman",
            "status": "SCHEDULED", "score": None, "source": "OpenLigaDB"}
    calls, stalled = [], []

    def intercept(route):
        path = urlsplit(route.request.url).path
        if path == "/api/v1/fixtures/daily":
            calls.append(path)
            if len(calls) == 1:
                if width == 1920:
                    stalled.append(route)
                else:
                    route.fulfill(status=503, json={"detail": "ISOLATED_TEST_ERROR"})
                return
            route.fulfill(json={
                "day": day, "partition_matches": 28, "failures": [],
                "blocked_leagues": [{"league_id": "tr.1", "reason": "BLOCKED_SOURCE_LICENSE"}],
                "sql_coverage": {"status": "AVAILABLE", "active_matches": 6, "linked_matches": 1,
                                 "unmatched_matches": 5},
                "matches": [
                    {**base, "id": MATCH, "home_team": "Test Gelecek", "sql_match_id": MATCH,
                     "kickoff_time": day + "T19:00:00Z"},
                    {**base, "id": "elapsed", "home_team": "Test Geçmiş", "kickoff_time": day + "T07:00:00Z"},
                    {**base, "id": "finished", "home_team": "Test Tamamlanmış", "status": "FINISHED",
                     "kickoff_time": day + "T06:00:00Z", "score": [0, 0]},
                ],
            })
        elif path == "/api/v1/predictions/daily":
            route.fulfill(json={"status": "NO_ELIGIBLE_FIXTURES", "published": [], "statistical": []})
        elif path == "/api/v1/matches":
            route.fulfill(json=[])
        else:
            route.fulfill(status=503, json={"detail": "ISOLATED_TEST_ERROR"})

    page.route("**/api/v1/**", intercept)
    try:
        page.goto(BASE)
        page.get_by_role("tab", name="Yaklaşan Bülten").click()
        expect(page.get_by_role("alert").get_by_text("Veri kaynağına bağlanılamadı")).to_be_visible()
        if width == 1920:
            expect(page.get_by_role("alert").get_by_text("Günlük fikstür isteği zaman aşımına uğradı", exact=False)).to_be_visible()
            stalled.pop().abort()
        page.get_by_role("button", name="Yeniden dene").press("Enter")
        panel = page.get_by_role("tabpanel", name="Yaklaşan Bülten")
        expect(panel.get_by_text("Kimliği eşleşen 1", exact=False)).to_be_visible()
        expect(panel.get_by_text("kaynak/lisans engeli", exact=False)).to_be_visible()
        expect(panel.get_by_text("Test Gelecek", exact=True)).to_be_visible()
        expect(panel.get_by_text("Test Geçmiş", exact=True)).to_have_count(0)
        expect(panel.get_by_text("Test Tamamlanmış", exact=True)).to_have_count(0)
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
        assert page.evaluate("document.documentElement.clientWidth - document.querySelector('.shell > .main').getBoundingClientRect().right <= 2")
        card = panel.get_by_role("link", name="Test Gelecek – Test Deplasman maç analizini aç")
        target = urlsplit(card.get_attribute("href")).path
        assert target.startswith("/matches/fixture")
        card.press("Enter")
        expect(page.get_by_role("heading", name="Gelişmiş maç analizi")).to_be_visible()
        assert urlsplit(page.url).path == target
        print(f"Chromium {width}px reconciled bulletin, retry and layout PASS")
    finally:
        context.close()


def exercise_recorded_home(browser, width, path):
    data = json.loads(Path(path).read_text(encoding="utf8"))
    assert data["status"] == "AVAILABLE" and not data["published"]
    assert data["statistical"] and all(not row["markets"] for row in data["statistical"])
    first = data["statistical"][0]
    context = browser.new_context(viewport={"width": width, "height": 844},
                                  is_mobile=width == 390, has_touch=width == 390)
    page = context.new_page()
    page.route("**/api/v1/predictions/daily", lambda route: route.fulfill(json=data))
    page.route("**/api/v1/matches?*", lambda route: route.fulfill(json=[]))
    try:
        page.goto(BASE)
        expect(page.get_by_role("tab", name="AI Tahminleri", exact=False)).to_have_attribute("aria-selected", "true")
        panel = page.get_by_role("region", name="İstatistiksel analizler")
        card = panel.locator("article").first
        expect(card.get_by_role("heading", name=f"{first['home_team']} — {first['away_team']}")).to_be_visible()
        expect(card.get_by_text("Önizleme", exact=False)).to_be_visible()
        expect(card.get_by_text("model olasılığı", exact=False)).to_have_count(0)
        href = card.get_by_role("link", name="Detaylı Analiz").get_attribute("href")
        assert parse_qs(urlsplit(href).query)["match_id"] == ["fixture:" + first["match_id"]]
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
        print(f"Chromium {width}px real read-only API cards PASS")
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
                    for width in (390, 768, 1440, 1920):
                        for delivery in ("SNAPSHOT", "COMPUTED"):
                            exercise(browser, width, delivery)
                        for empty in (False, True):
                            exercise_home(browser, width, empty=empty)
                        exercise_bulletin(browser, width)
                        if path := os.getenv("MA_REAL_DAILY_FEED"):
                            exercise_recorded_home(browser, width, path)
                finally:
                    browser.close()
        finally:
            server.terminate()


if __name__ == "__main__":
    main()
