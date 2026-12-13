"""Chromium bulletin-to-analysis smoke against the built Next.js app and an API fixture."""
from datetime import date
import json
import os
from pathlib import Path
import subprocess
import time
from urllib.parse import parse_qs, urlsplit
from urllib.request import urlopen

from playwright.sync_api import Error as PlaywrightError, sync_playwright, expect

ROOT = Path(__file__).resolve().parents[1]
BASE = "http://127.0.0.1:3107"
DAY = date(2026, 11, 25).isoformat()
LEAGUE, SEASON = "de.bl1", "2026-2027"
HOME, AWAY = "FC Bayern München", "Borussia Dortmund"
MATCH = "75bcb35e-b250-4dae-8e4b-4b1df22ad42d"


def team(name):
    empty = {"matches": 0, "first_date": None, "last_date": None}
    window = {"matches": 5, "first_date": "2026-10-01", "last_date": "2026-11-22",
              "form": ["W", "D", "L", "W", "W"], "goals_for": 1.6, "goals_against": 0}
    technical = {"corners_for": {"average": 4, "total": 8, "matches": 2},
                 "red_cards": {"average": 0, "total": 0, "matches": 2}}
    return {"team": name, "form": window, "home": {**empty, "matches": 2, "points_per_match": 3},
            "away": empty, "goal_trends": empty,
            "windows": {"5": window, "10": {"matches": 5, "status": "INSUFFICIENT_DATA"}, "20": empty},
            "technical": {"status": "AVAILABLE", "metrics": technical,
                          "windows": {"5": {"fixtures": 5, "metrics": technical, "home": technical, "away": {}}}},
            "coverage": {"eligible": 5, "used": 5, "unscored": 2, "unproven": 0, "requested": 10}}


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
                "status": "AVAILABLE", "mode": "historical",
                "assessment": {"advantage": "NET_AVANTAJ_YOK", "scores": [62, 58], "gap": 4,
                               "edge_threshold": 5, "weights": {"form": .25, "venue": .25, "attack": .25, "defense": .25},
                               "components": [{}, {}], "stronger_indicators": [[], []]},
                "cutoff": f"{DAY}T00:00:00+03:00", "generated_at": f"{DAY}T06:00:00+03:00",
                "teams": [team(HOME), team(AWAY)],
                "ai_commentary": {"model": "test-model", "sections": {"summary": [
                    {"evidence_id": "test-form", "text": "Sentetik istatistiksel yorum"},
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
            expect(commentary.get_by_text("Bu maç için arşivlenmiş AI yorumu bulunamadı.", exact=False)).to_be_visible()
        expect(page.get_by_role("group", name=f"{HOME} – {AWAY}")).to_be_visible()
        page.get_by_text("Maç ve analiz seçimi", exact=True).click()
        expect(page.get_by_role("combobox", name="Lig", exact=True)).to_have_value(LEAGUE)
        expect(page.get_by_role("combobox", name="Sezon", exact=True)).to_have_value(SEASON)
        expect(page.get_by_role("combobox", name="Ev sahibi", exact=True)).to_have_value(HOME)
        expect(page.get_by_role("combobox", name="Deplasman", exact=True)).to_have_value(AWAY)
        expect(page.get_by_text("Fikstür sürümü abcdef012345", exact=False)).to_be_hidden()
        page.get_by_text("Kaynak, örneklem ve teknik detaylar", exact=True).click()
        expect(page.get_by_text("Hazır arşiv analizi" if delivery == "SNAPSHOT" else "İstek üzerine hesaplandı", exact=False)).to_be_visible()
        expect(page.get_by_text("Fikstür sürümü abcdef012345", exact=False)).to_be_visible()
        expect(page.get_by_text(f"{HOME} n=5", exact=False)).to_be_visible()
        picker = page.get_by_role("group", name="Form penceresi")
        goals = page.get_by_role("heading", name="Gol istatistikleri", exact=True).locator("..")
        baseline_calls = len(comparison_requests)
        for size in (5, 10, 20):
            picker.get_by_role("button", name=f"Son {size} maç").click()
            expect(picker.get_by_role("button", name=f"Son {size} maç")).to_have_attribute("aria-pressed", "true")
            expect(page.locator(f'[data-form-window="{size}"]')).to_have_count(2)
            if size == 5:
                expect(page.locator('[data-form-window="5"] li[aria-label="Beraberlik"]')).to_have_count(2)
                expect(goals.get_by_text("0", exact=True)).to_have_count(2)
            else:
                expect(goals.get_by_text("Bu pencere için gol verisi yok.")).to_have_count(2)
        assert len(comparison_requests) == baseline_calls
        expect(page.locator('meter[max="100"][value="62"]')).to_have_count(1)
        technical = page.get_by_role("region", name="Korner ve kart kapsamı")
        expect(technical.locator("meter")).to_have_count(0)
        picker.get_by_role("button", name="Son 5 maç").click()
        expect(technical.locator('meter[value="0"]')).to_have_count(2)
        expect(technical.get_by_text("Toplam 8", exact=False)).to_have_count(2)
        technical.get_by_role("button", name="Deplasman").click()
        expect(technical.locator("meter")).to_have_count(0)
        expected = {"league": [LEAGUE], "season": [SEASON], "day": [DAY], "home_team": [HOME],
                    "away_team": [AWAY], "match_id": [MATCH] }
        assert comparison_requests and all({k: v for k, v in request.items() if k not in ("include_technical", "include_commentary")} == expected for request in comparison_requests)
        assert {(r["include_technical"][0], r["include_commentary"][0]) for r in comparison_requests} == {("false", "false"), ("true", "false"), ("false", "true")}
        expect(page.get_by_role("combobox", name="Ev sahibi", exact=True)).to_be_enabled()
        expect(page.get_by_role("combobox", name="Deplasman", exact=True)).to_be_enabled()
        expect(page.get_by_role("button", name="Analiz et", exact=True)).to_be_enabled()
        assert len(season_catalog) > catalog_before
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
        print(f"Chromium {width}px {delivery} PASS")
    finally:
        context.close()


def exercise_loader(browser, width, outcome):
    context = browser.new_context(viewport={"width": width, "height": 900},
                                  is_mobile=width == 390, has_touch=width == 390,
                                  reduced_motion="reduce" if width == 768 else "no-preference")
    page = context.new_page()
    paused = []
    requests = []
    page.add_init_script("""
        window.loaderPhases = [];
        new MutationObserver(() => {
            const loader = document.querySelector('body > [data-phase]');
            if (loader) window.loaderPhases.push({
                phase: loader.dataset.phase,
                value: loader.querySelector('[role="progressbar"]')?.getAttribute('aria-valuenow'),
            });
        }).observe(document, { subtree: true, childList: true, attributes: true,
                              attributeFilter: ["data-phase"] });
    """)
    if outcome == "timeout":
        page.add_init_script("""
            const timeout = AbortSignal.timeout.bind(AbortSignal);
            AbortSignal.timeout = ms => timeout(Math.min(ms, 850));
        """)

    def intercept(route):
        path = urlsplit(route.request.url).path
        if path.endswith("/daily-fixtures"):
            route.fulfill(json={"day": DAY, "season": SEASON, "failures": [], "blocked_leagues": [],
                "matches": [{"id": MATCH, "league_id": LEAGUE, "league_name": "Bundesliga",
                             "home_team": HOME, "away_team": AWAY, "date": DAY, "kickoff_time": None,
                             "status": "FIXTURE_ONLY", "score": None, "verification": "SOURCE_REPORTED"}]})
        elif path.endswith("/analysis/r2/teams"):
            route.fulfill(json={"teams": [HOME, AWAY], "fixtures": []})
        elif path.endswith("/daily-match"):
            flags = parse_qs(urlsplit(route.request.url).query)
            if flags.get("include_technical") == ["true"] or flags.get("include_commentary") == ["true"]:
                route.fulfill(status=503, json={"detail": "EXTRA_UNAVAILABLE"})
            else:
                requests.append(route.request)
                paused.append(route)
        else:
            route.fulfill(status=503, json={"detail": "OFFLINE_SMOKE"})

    page.route("**/api/v1/**", intercept)
    try:
        page.goto(f"{BASE}/analysis?day={DAY}")
        page.get_by_role("region", name="Yedi lig günlük R2 fikstürü").get_by_role("link", name="Analiz Et").click()
        loading = page.get_by_role("progressbar", name="Tahmini ilerleme")
        expect(loading).to_be_visible()
        overlay = page.get_by_role("region", name="Maç analizi", exact=True)
        assert overlay.evaluate("""element => {
            const { x, y, width, height } = element.getBoundingClientRect();
            const { position, zIndex } = getComputedStyle(element);
            return element.parentElement === document.body && position === "fixed" &&
                   zIndex === "99999" && x === 0 && y === 0 &&
                   width === innerWidth && height === innerHeight;
        }""")
        assert page.locator(".shell").evaluate("""shell =>
            getComputedStyle(shell).visibility === "hidden" && !!shell.closest("[inert]")""")
        assert page.evaluate("""[document.documentElement, document.body]
            .every(node => getComputedStyle(node).overflowY === "hidden")""")
        assert int(loading.get_attribute("aria-valuenow")) < 100
        assert loading.evaluate("""element => {
            const { x, y, width, height } = element.getBoundingClientRect();
            return Math.abs(x + width / 2 - innerWidth / 2) < 1 &&
                   Math.abs(y + height / 2 - innerHeight / 2) < 1;
        }""")
        balls = overlay.get_by_text("⚽", exact=True)
        expect(balls).to_have_count(3)
        animation = balls.first.evaluate("(ball) => getComputedStyle(ball.parentElement).animationName")
        if width == 768:
            assert animation == "none"
        else:
            assert animation != "none"
        if outcome == "success":
            if directory := os.getenv("MA_V53_LOADER_SCREENSHOTS"):
                path = Path(directory)
                page.screenshot(path=path / f"MA-ANALIZ-V5.3-Tam-Ekran-{width}px.png", animations="disabled")
            assert not page.evaluate("window.loaderPhases.some(({ value }) => value === '100')")
            paused.pop(0).fulfill(json={"analysis_delivery": "COMPUTED", "teams": [team(HOME), team(AWAY)],
                                        "status": "INSUFFICIENT_DATA", "assessment": None, "mode": "historical"})
            page.wait_for_function("window.loaderPhases.some(({ phase, value }) => phase === 'complete' && value === '100')")
            expect(page.get_by_role("heading", name="Takım formu", exact=True)).to_be_visible()
            assert len(requests) == 1
        elif outcome == "cancel":
            page.get_by_role("button", name="İptal et").click()
            expect(loading).to_have_count(0)
            expect(page.get_by_role("progressbar", name="Analiz tamamlandı")).to_have_count(0)
            assert len(requests) == 1
        else:
            if outcome == "error":
                paused.pop(0).fulfill(status=503, json={"detail": "VERIFIED_ARCHIVE_UNAVAILABLE"})
            message = "Analiz isteği zaman aşımına uğradı." if outcome == "timeout" else "Doğrulanmış R2 arşivi şu anda okunamadı."
            expect(page.get_by_role("alert").get_by_text(message, exact=False)).to_be_visible()
            expect(page.get_by_role("progressbar", name="Analiz tamamlandı")).to_have_count(0)
            page.get_by_role("button", name="Yeniden dene").click()
            expect(loading).to_be_visible()
            assert len(requests) == 2
            if outcome == "error":
                paused.pop(0).fulfill(status=503, json={"detail": "VERIFIED_ARCHIVE_UNAVAILABLE"})
            page.get_by_role("button", name="Geri dön").click()
            assert not page.evaluate("window.loaderPhases.some(({ value }) => value === '100')")
        expect(overlay).to_have_count(0)
        expect(page.locator(".shell")).to_be_visible()
        assert page.locator(".shell").evaluate('shell => !shell.closest("[inert]")')
        assert page.evaluate("""[document.documentElement, document.body]
            .every(node => node.style.overflow !== "hidden")""")
        print(f"Chromium {width}px loader {outcome} PASS")
    finally:
        for route in paused:
            try:
                route.abort()
            except PlaywrightError:
                pass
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
        # FootballHome is still mounted in the Stitch preview, not the split landing.
        page.goto(f"{BASE}/stitch-preview")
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
        page.goto(f"{BASE}/stitch-preview")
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


def exercise_split_landing(browser, width, *, empty):
    """Check the actual current root; keep the separate legacy card assertions."""
    context = browser.new_context(viewport={"width": width, "height": 900},
                                  is_mobile=width == 390, has_touch=width == 390)
    page = context.new_page()
    requests = []
    def intercept(route):
        request = urlsplit(route.request.url)
        requests.append((route.request.method, request.path))
        if request.path == "/api/v1/fixtures/daily":
            day = parse_qs(request.query).get("day", [""])[0]
            row = {"id": MATCH, "date": day, "league_id": LEAGUE, "league_name": "Bundesliga",
                   "status": "SCHEDULED", "kickoff_time": f"{day}T20:30:00+03:00",
                   "home_team": HOME, "away_team": AWAY}
            route.fulfill(json={"matches": [] if empty else [row], "odds_status": "NO_PIN"})
        elif request.path == "/api/v1/v6/daily/predictions":
            route.fulfill(json={"predictions": [], "status": "EXPERIMENTAL"})
        elif request.path == "/api/v1/health":
            route.fulfill(json={"status": "ok"})
        elif request.path == "/api/v1/local-archive":
            route.fulfill(json={"items": [], "partitions": [], "manifest": "synthetic"})
        else:
            route.fulfill(status=503, json={"detail": "OFFLINE_SMOKE"})
    page.route("**/api/v1/**", intercept)
    try:
        page.goto(BASE)
        matches = page.get_by_role("link", name="Maç Analizleri platformuna gir")
        odds = page.get_by_role("link", name="Oran Analizi modülünü incele")
        expect(matches).to_have_attribute("href", "/genel-bakis")
        expect(odds).to_have_attribute("href", "/oran-analizi")
        expect(matches.get_by_text(f"Canlı 0 · bugün {0 if empty else 1} maç", exact=True)).to_be_visible()
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
        odds.click()
        expect(page).to_have_url(f"{BASE}/oran-analizi")
        page.get_by_role("link", name="Maç Listesi", exact=True).click()
        expect(page).to_have_url(f"{BASE}/oran-analizi/maclar")
        if empty:
            expect(page.get_by_text("Seçilen tarih ve ligde maç bulunamadı.")).to_be_visible()
        else:
            row = page.locator(f'[data-fixture-id="{MATCH}"]')
            expect(row.get_by_text(HOME, exact=True)).to_be_visible()
            expect(row.get_by_text(AWAY, exact=True)).to_be_visible()
            expect(row.locator('[aria-label$=": piyasa verisi yok"]')).to_have_count(3)
        assert any(path == "/api/v1/fixtures/daily" for _, path in requests)
        assert all(method in ("GET", "HEAD") for method, _ in requests)
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
        print(f"Chromium {width}px split landing {'EMPTY' if empty else 'FIXTURES'} PASS")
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
                        exercise_loader(browser, width, "success")
                        for delivery in ("SNAPSHOT", "COMPUTED"):
                            exercise(browser, width, delivery)
                        for empty in (False, True):
                            exercise_home(browser, width, empty=empty)
                            exercise_split_landing(browser, width, empty=empty)
                        if path := os.getenv("MA_REAL_DAILY_FEED"):
                            exercise_recorded_home(browser, width, path)
                    for outcome in ("error", "timeout", "cancel"):
                        exercise_loader(browser, 390, outcome)
                finally:
                    browser.close()
        finally:
            server.terminate()


if __name__ == "__main__":
    main()
