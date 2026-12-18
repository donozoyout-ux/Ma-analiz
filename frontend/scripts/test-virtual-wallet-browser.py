"""Browser-local wallet smoke test using synthetic fixture/odds data only."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
import os
import subprocess
import time
from urllib.parse import urlsplit, parse_qs
from urllib.request import urlopen
from playwright.sync_api import sync_playwright, expect

ROOT=Path(__file__).resolve().parents[1]
BASE="http://127.0.0.1:3115"
def exercise(browser,width):
    context=browser.new_context(viewport={"width":width,"height":900},timezone_id="Europe/Istanbul",locale="tr-TR")
    page=context.new_page()
    now=datetime.now(timezone.utc)
    # Tomorrow in Istanbul, with a future kickoff and earlier source observation.
    tomorrow=(now+timedelta(hours=3)).date()+timedelta(days=1)
    kickoff=datetime.combine(tomorrow,datetime.min.time(),tzinfo=timezone.utc)+timedelta(hours=18)
    stamp=(now-timedelta(minutes=5)).isoformat()
    obs={"observed_at":stamp,"provider_last_polled_at":stamp,"odds":{"home_win":1.8}}
    fixtures=[{"id":"test-a","date":tomorrow.isoformat(),"league_id":"uefa.ecl","home_team":"Test Ev A","away_team":"Test Dep A","status":"SCHEDULED","kickoff_time":kickoff.isoformat(),"score":None,"odds_summary":{"first":obs,"latest":obs,"observations":1,"distinct_polls":1}},
              {"id":"test-b","date":tomorrow.isoformat(),"league_id":"uefa.ecl","home_team":"Test Ev B","away_team":"Test Dep B","status":"SCHEDULED","kickoff_time":kickoff.isoformat(),"score":None}]
    tomorrow_calls=[]
    def intercept(route):
        assert route.request.method=="GET"
        u=urlsplit(route.request.url)
        if u.path.endswith("/fixtures/daily"):
            if parse_qs(u.query).get("day")!=[tomorrow.isoformat()]:
                route.fulfill(json={"matches":[]})
                return
            tomorrow_calls.append(True)
            if len(tomorrow_calls)==1:
                route.fulfill(json={"matches":[{**fixtures[0],"odds_summary":None},fixtures[1]],"odds_refresh":"LOADING"})
            else:
                route.fulfill(json={"matches":fixtures,"odds_refresh":"IDLE"})
        elif u.path.endswith("/coupon-models"):
            route.fulfill(json={"state":"READY","items":[dict(id="test-a",league="uefa.ecl",home="Test Ev A",away="Test Dep A",kickoff=kickoff.isoformat(),
              sample=[10,8],latest=["2025-10-10","2025-10-15"],simulation=dict(trials=10000,outcomes=[6000,2500,1500],over25=5000,btts=6000))]})
        elif u.path.endswith("/v6/daily/predictions"):
            route.fulfill(json={"status":"EXPERIMENTAL","storage":"R2_VERIFIED","publishable":False,"predictions":[]})
        else: route.fulfill(json={})
    page.route("**/api/v1/**",intercept)
    try:
        page.goto(BASE+"/kupon-simulasyonu")
        expect(page.get_by_role("heading",name="Kupon simülasyonu")).to_be_visible()
        page.get_by_label("Başlangıç sanal TL bakiyesi").fill("1000")
        page.get_by_role("button",name="Sanal bakiye oluştur").click()
        page.get_by_role("button",name="Yarın",exact=True).click()
        a=page.get_by_role("button",name="Test Ev A Test Dep A Maç sonucu 1",exact=True)
        expect(a).to_be_visible()
        expect(a).to_contain_text("1,80",timeout=15000)
        expect(page.get_by_text("Piyasa oranları yükleniyor…")).to_have_count(0)
        expect(page.get_by_text("Bzzoiro · Son kontrol",exact=False)).to_be_visible()
        wizard=page.get_by_role("region",name="Akıllı kupon sihirbazı")
        expect(wizard).to_contain_text("1 uygun maç",timeout=18000)
        expect(wizard).to_contain_text("%60")
        wizard.get_by_role("button",name="Günün kuponu · 3–4 oran").click()
        expect(wizard.get_by_role("button",name="3–4 aralığını kapat")).to_be_visible()
        wizard.get_by_role("button",name="3–4 aralığını kapat").click()
        wizard.get_by_label("Sihirbaz tutarı (sanal TL)").fill("100")
        wizard.get_by_role("button",name="Sanal kupona aktar").click()
        expect(page.get_by_text("₺180,00",exact=True)).to_be_visible()
        page.get_by_role("button",name="Temizle",exact=True).click()
        page.get_by_role("button",name="Kendi oranımı gir").click()
        a.click()
        expect(page.get_by_label("Senaryo oranı",exact=True)).to_be_visible()
        page.get_by_role("button",name="Vazgeç").click()
        page.get_by_role("button",name="Piyasa oranlarını kullan").click()
        a.click()
        page.get_by_role("button",name="Test Ev B Test Dep B Maç sonucu 1",exact=True).click()
        page.get_by_label("Senaryo oranı",exact=True).fill("2,10")
        page.get_by_role("button",name="Seç",exact=True).click()
        expect(page.get_by_text("3,78",exact=True)).to_be_visible()
        page.get_by_label("Kupon tutarı (sanal TL)").fill("100")
        expect(page.get_by_text("Tümü tutarsa sanal dönüş")).to_be_visible()
        expect(page.get_by_text("₺378,00",exact=True)).to_be_visible()
        page.get_by_role("button",name="Sanal kuponu kaydet").click()
        expect(page.get_by_text("₺900,00",exact=True)).to_be_visible()
        expect(page.get_by_text("Sonuç bekleniyor",exact=True)).to_be_visible()
        page.reload()
        expect(page.get_by_text("₺900,00",exact=True)).to_be_visible()
        expect(page.get_by_text("Sonuç bekleniyor",exact=True)).to_be_visible()
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
        print(f"Virtual wallet {width}px PASS; synthetic only")
    finally: context.close()

def main():
    env={**os.environ,"PORT":"3115","HOSTNAME":"127.0.0.1"}
    process=subprocess.Popen(["node",".next/standalone/server.js"],cwd=ROOT,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    try:
        for _ in range(80):
            try:
                with urlopen(BASE+"/kupon-simulasyonu",timeout=2) as r:
                    if r.status==200:break
            except Exception: time.sleep(.5)
        else: raise RuntimeError("Next server not ready")
        with sync_playwright() as p:
            browser=p.chromium.launch()
            try:
                for width in (390,1280):exercise(browser,width)
            finally:browser.close()
    finally:
        process.terminate()
        process.wait(timeout=10)

if __name__=="__main__":main()
