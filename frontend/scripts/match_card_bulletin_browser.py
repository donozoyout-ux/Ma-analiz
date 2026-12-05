from datetime import datetime
import json
import os
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from playwright.sync_api import expect

DAY, NEXT = "2026-12-05", "2026-12-06"
KICKOFF = DAY + "T17:00:00+03:00"


def fixture(match_id, league, home, away, day=DAY, **extra):
    return {
        "id": match_id, "league_id": league, "league_name": {"de.bl1": "Bundesliga", "en.pl": "Premier League"}[league],
        "home_team": home, "away_team": away, "date": day, "kickoff_time": None,
        "status": "FIXTURE_ONLY", "score": None, **extra,
    }


def exercise_bulletin(browser, base, width, *, recorded=False):
    context = browser.new_context(viewport={"width": width, "height": 844}, is_mobile=width == 390, has_touch=width == 390)
    page = context.new_page()
    page.clock.install(time=datetime.fromisoformat(DAY + "T10:30:00+03:00"))
    timed = fixture("fixture-a", "de.bl1", "Bayern München", "Borussia Dortmund",
                    kickoff_time=KICKOFF, status="SCHEDULED", source="OpenLigaDB")
    date_only = fixture("fixture-b", "en.pl", "Manchester United", "Newcastle United")
    next_day = fixture("fixture-c", "en.pl", "Liverpool", "Brighton", NEXT)
    finished = fixture("fixture-d", "de.bl1", "FC Augsburg", "Mainz", score=[2, 1], status="SOURCE_SCORE_REPORTED")
    feeds = {DAY: [timed, date_only, finished], NEXT: [next_day]}
    predictions = {
        "day": DAY, "failures": [],
        "blocked_leagues": [{"league_id": "tr.1", "reason": "BLOCKED_SOURCE_LICENSE"}],
        "matches": [
            {"match_id": timed["id"], "league": "de.bl1", "day": DAY, "kickoff": KICKOFF,
             "prediction_status": "CALIBRATED", "publication_status": "UNPUBLISHED",
             "markets": {"1X2": {"selection": "1", "probability": .55}, "BTTS": {"selection": "YES", "probability": .63}},
             "ai_summary": "Ev sahibi iç sahada puan kazandı."},
            {"match_id": date_only["id"], "league": "en.pl", "day": DAY, "kickoff": None,
             "prediction_status": "MODEL_NOT_CALIBRATED", "markets": {"1X2": {"selection": "1", "probability": .99}},
             "statistics": [{"windows": {"5": {"status": "AVAILABLE", "goals_for": 1.2}}},
                            {"windows": {"5": {"status": "AVAILABLE", "goals_for": 1.8}}}]},
        ],
    }
    if recorded:
        fixture_report = json.loads(Path(os.environ["MA_REAL_BULLETIN_FIXTURES"]).read_text(encoding="utf-8"))
        feeds[DAY] = fixture_report["matches"]
        predictions = json.loads(Path(os.environ["MA_REAL_BULLETIN_PREDICTIONS"]).read_text(encoding="utf-8"))
    requests = []

    def intercept(route):
        request = urlsplit(route.request.url)
        day = parse_qs(request.query).get("day", [DAY])[0]
        if request.path == "/api/v1/predictions/bulletin":
            requests.append(day)
            if day == DAY:
                route.fulfill(json=predictions)
            else:
                route.fulfill(status=504, json={"detail": "TEST_TIMEOUT"})
        elif request.path == "/api/v1/source-bulletin":
            route.fulfill(json={"day": DAY, "window_start": "2026-12-02", "window_end": "2026-12-12",
                                "matches": [], "available_leagues": [], "failures": [], "last_observed_at": KICKOFF})
        elif request.path in ("/api/v1/fixtures/daily", "/api/v1/archive/r2/daily-fixtures",
                              "/api/v1/archive/r2/upcoming-fixtures"):
            matches = feeds.get(day, [])
            if request.path != "/api/v1/fixtures/daily":
                matches = [{**item, "kickoff_time": None} for item in matches]
            route.fulfill(json={"day": day, "season": "2026-2027", "matches": matches,
                                "failures": [], "blocked_leagues": predictions["blocked_leagues"]})
        elif request.path == "/api/v1/matches":
            route.fulfill(json={"items": [], "warnings": [], "as_of": KICKOFF, "next_cursor": None})
        else:
            route.fulfill(status=503, json={"detail": "OFFLINE_SMOKE"})

    page.route("**/api/v1/**", intercept)
    try:
        page.goto(f"{base}/matches")
        region = page.get_by_role("region", name="Günlük ve yaklaşan futbol maçları")
        region.get_by_label("Maç tarihi filtresi").fill(DAY)
        cards = region.locator(".fixture-match-card")
        if recorded:
            expect(cards).to_have_count(len(feeds[DAY]))
            expect(region.get_by_text("Model kalibre edilmedi").first).to_be_visible()
            france = [row for row in predictions["matches"] if row["league"] == "fr.1"]
            expected_form = sum(len(row.get("statistics", [])) == 2 and all(
                team["windows"]["5"]["status"] == "AVAILABLE" for team in row["statistics"]) for row in france)
            expected_unavailable = sum(row["prediction_status"] == "HISTORY_UNAVAILABLE" for row in france)
            france_cards = cards.filter(has_text="Ligue 1")
            expect(france_cards.get_by_text("İstatistiksel önizleme", exact=False)).to_have_count(expected_form)
            expect(france_cards.get_by_text("Analiz kaynağına ulaşılamadı")).to_have_count(expected_unavailable)
            expect(region.get_by_label("Model olasılığı")).to_have_count(0)
            print(f"Chromium {width}px 25 real bulletin fixtures, {expected_form} Ligue 1 previews and no percentages PASS")
            return

        expect(cards).to_have_count(2)
        card = cards.filter(has_text="Bayern München")
        expect(card.get_by_label("Model olasılığı").first).to_have_text("%55")
        expect(card.get_by_text("Ev sahibi iç sahada puan kazandı.")).to_be_visible()
        expect(card.get_by_label("Maç skoru henüz yok")).to_contain_text("Skor —")
        expect(cards.filter(has_text="Newcastle United").get_by_text("Model kalibre edilmedi")).to_be_visible()
        expect(region.get_by_text("Son 5 maç gol ort. 1,2 / 1,8", exact=False)).to_be_visible()
        expect(region.get_by_label("Model olasılığı")).to_have_count(2)
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
        region.get_by_role("button", name="Liste görünümü").click()
        expect(region.locator("thead th").get_by_text("AI Tahmin")).to_be_attached()
        expect(region.get_by_text("%55")).to_be_visible()
        region.get_by_role("button", name="Premier League", exact=True).click()
        expect(region.get_by_text("Bayern München", exact=False)).to_have_count(0)
        region.get_by_label("Takım ara").fill("bilinmeyen")
        expect(region.get_by_text("Seçilen filtrelerde maç bulunamadı")).to_be_visible()
        region.get_by_label("Takım ara").fill("")
        region.get_by_label("Maç tarihi filtresi").fill(NEXT)
        expect(region.get_by_text("Liverpool", exact=False)).to_be_visible()
        expect(region.get_by_text("Tahmin verisine ulaşılamadı")).to_be_visible()
        expect(region.get_by_text("%55")).to_have_count(0)
        assert NEXT in requests
        region.get_by_label("Maç tarihi filtresi").fill(DAY)
        region.get_by_role("button", name="Tümü", exact=True).click()
        page.get_by_role("button", name="Tamamlanan", exact=True).click()
        expect(region.get_by_text("2 – 1")).to_be_visible()
        page.get_by_role("button", name="Yaklaşan", exact=True).click()
        region.get_by_role("button", name="Kart görünümü").click()
        link = card.get_by_role("link", name="Bayern München – Borussia Dortmund maç analizini aç")
        expect(link).to_be_visible()
        assert parse_qs(urlsplit(link.get_attribute("href")).query)["match_id"] == ["fixture:fixture-a"]
        card.click(position={"x": 15, "y": 15})
        expect(page.get_by_role("heading", name="Gelişmiş maç analizi")).to_be_visible()
        page.goto(base)
        page.get_by_role("tab", name="Yaklaşan Bülten", exact=False).click()
        home = page.get_by_role("region", name="Günlük ve yaklaşan futbol maçları")
        expect(home.locator(".fixture-match-card").first.get_by_text("AI Tahmin")).to_be_visible()
        expect(page.get_by_role("heading", name="7 Lig · Günlük maçlar")).to_have_count(0)
        expect(home.get_by_text("%55")).to_be_visible()
        page.clock.fast_forward(23_402_000)
        expect(home.get_by_text("Maç önü tahmin süresi doldu")).to_be_visible()
        expect(home.get_by_text("%55")).to_have_count(0)
        print(f"Chromium {width}px cards, list, filters, score, navigation and API timeout PASS")
    finally:
        context.close()
