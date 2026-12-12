"""Run against the isolated local_archive server and a matching Next build."""
import sys
from pathlib import Path
from uuid import uuid5, NAMESPACE_URL
from zoneinfo import ZoneInfo

import pyarrow.parquet as pq
from playwright.sync_api import sync_playwright, expect

root, output = map(Path, sys.argv[1:3])
url = "http://127.0.0.1:3163"
zone = ZoneInfo("Europe/Istanbul")


def check(page, league, team):
    rows = []
    for path in root.glob(f"season=*/league={league}/data.parquet"):
        rows.extend(pq.ParquetFile(path).read().to_pylist())
    page.goto(url + "/mac-merkezi")
    page.get_by_label("Arşiv ligi").select_option(league)
    card = page.locator('a[href*="?archive="]').filter(has_text=team).first
    expect(card).to_be_visible(timeout=12000)
    uid = card.get_attribute("href").split("=")[1]
    target, = [r for r in rows if str(uuid5(NAMESPACE_URL,
               "ma-analiz/bzzoiro/match/" + str(r["provider_match_id"]))) == uid]
    with page.expect_response("**/local-archive/" + uid) as event:
        card.click()
    assert event.value.status == 200
    expect(page.locator('[data-phase]')).to_have_count(0)
    expect(page.locator("h1")).to_contain_text(team)
    print(league, uid, target["home_team"], target["away_team"])
    for venue in ["Genel", "İç saha", "Deplasman"]:
        page.get_by_role("button", name=venue, exact=True).click()
        for n in (5, 10, 20):
            page.get_by_role("button", name="Son " + str(n), exact=True).click()
            for index, side in enumerate(("home", "away")):
                pid = target[side + "_provider_team_id"]
                history = []
                for row in rows:
                    if row["status"] != "FINISHED" or row["kickoff_utc"].astimezone(zone).date() >= target["kickoff_utc"].astimezone(zone).date():
                        continue
                    for pos, label in [("home","İç saha"),("away","Deplasman")]:
                        if row[pos+"_provider_team_id"] == pid and venue in ("Genel",label):
                            history.append((row["kickoff_utc"], row, pos))
                sample = sorted(history, reverse=True)[:n]
                result = []
                for label, key in [("Atılan gol","score"),("Korner","corners"),("Sarı kart","yellow_cards"),("Kırmızı kart","red_cards")]:
                    values = [r[pos+"_"+key] for _,r,pos in sample if r["home_"+key] is not None and r["away_"+key] is not None]
                    metric = page.locator(f'[data-metric="{label}"]').nth(index)
                    expect(metric).to_contain_text(f"({len(values)} maç)")
                    if len(values) >= 5:
                        avg = round(sum(values)/len(values), 2)
                        assert float(metric.locator("progress").get_attribute("value")) == avg
                        result.append(avg)
                    else:
                        expect(metric).to_contain_text("Yetersiz veri")
                print(venue,n,side,len(sample),result)
    for width in (390,768,1024,1440,1920):
        page.set_viewport_size({"width":width,"height":900})
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        if width in (390,1440):
            page.screenshot(path=output/f"{league}-{width}.png",full_page=True)
    return uid


with sync_playwright() as pw:
    browser = pw.chromium.launch()
    page = browser.new_page()
    page.set_default_timeout(7000)
    page.add_init_script("""window.phases = []
      new MutationObserver(() => {
        const phase = document.querySelector('[data-phase]')?.dataset.phase
        if (phase) window.phases.push(phase)
      }).observe(document,{childList:true,subtree:true,attributes:true})""")
    for league,team in [("es.1","Barcelona"),("en.pl","Aston Villa"),("de.bl1","Leverkusen")]:
        uid = check(page,league,team)
        print("loader",page.evaluate("Array.from(new Set(window.phases))"))
    page.emulate_media(reduced_motion="reduce")
    pattern = "**/local-archive/" + uid
    page.route(pattern, lambda route: route.abort())
    assert page.reload().status == 200
    expect(page.get_by_role("alert")).to_be_visible()
    page.unroute(pattern)
    page.get_by_text("Yeniden dene",exact=True).click()
    expect(page.locator("h1")).to_contain_text("Leverkusen")
    assert page.goto(url+"/mac-analisti?archive=invalid").status == 200
    page.get_by_role("button",name="Geri dön").click()
    page.wait_for_url("**/mac-merkezi")
    page.get_by_label("Arşiv ligi").select_option("tr.1")
    expect(page.get_by_text("Lisans kısıtlaması",exact=False).first).to_be_visible()
    page.get_by_label("Arşiv ligi").select_option("es.1")
    page.get_by_label("Arşiv sezonu").select_option("2024-2025")
    page.get_by_label("Arşiv takımı").fill("Barcelona")
    page.locator('a[href*="?archive="]').filter(has_text="Barcelona").first.click()
    expect(page.locator('[data-metric="Korner"]').first).to_contain_text("Yetersiz veri")
    browser.close()
