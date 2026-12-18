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
    day=(now+timedelta(hours=3)).date().isoformat()
    names=['Test Ev','Test Dep']
    extra_rows=[]
    match={'id':'demo','date':day,'home_team':names[0],'away_team':names[1],'league_id':'en.pl','kickoff_time':day+'T18:00:00Z','status':'SCHEDULED'}
    sample={'form':{'matches':6,'wins':3},'metrics':{}}
    teams=[dict(name=n,samples={f'{v}-{k}':sample for v in ('all','away','home') for k in (5,10,20)}) for n in names]
    info=dict(id='demo',teams=names,day=day,state='READY',technical='IDLE',base=300,extra=400,
        eligible=12,sample=[6,6],latest=day,cutoff=day,metrics=[{'half_goals':{'n':6,'total':1.25,'over0':.75}}]*2,
        power=[dict(form=55,attack=60,defence=70,total=61)]*2,similar=[],
        simulation=dict(trials=10000,outcomes=[4000,3000,3000],goals=[1,1],top=[dict(score=[1,0],count=1000)],over15=7000,over35=2000,over25=4000,btts=4000),
        season_model=dict(probabilities={"1X2":[.45,.25,.30],"BTTS":[.4,.6]},reference=50,
                          through=[day,day],sample=[8,9]),
        benchmark=dict(n=8,hits=[4,3],brier=[.52,.63]))
    records=[dict(match_id=str(i),league='en.pl' if i!=6 else 'it.1',publishable=True,
        kickoff='2024-01-01T13:00:00Z',created_at='2024-01-01T12:00:00Z',output={'1X2':[.5,.3,.2]},
        evaluation={'1X2':dict(status='correct' if i<4 else 'incorrect',actual=0 if i<4 else 1,verified=i!=5,pick=0)}) for i in range(7)]
    projections=[]
    def intercept(route):
        path=urlsplit(route.request.url).path
        if path.endswith('/home-calendar'):
            route.fulfill(json=dict(day=day,leagues={k:[dict(day=day,home='Home '+k,away='Away',time='20:00')] for k in ['tr.1','en.2','be.1','nl.1']}))
        elif path.endswith('/coupon-models'): route.fulfill(json=dict(items=projections))
        elif path.endswith('/daily'): route.fulfill(json={'matches':[match,*extra_rows] if 'day='+day in route.request.url else []})
        elif path.endswith('/demo'): route.fulfill(json=dict(id='demo',teams=teams))
        elif path.endswith('/insights'): route.fulfill(json=info)
        elif path.endswith('/local-archive'): route.fulfill(json=dict(items=[],partitions=[],total=0))
        elif path.endswith('/performance'):
            route.fulfill(json=dict(models=[], status='EXPERIMENTAL', primary=dict(
                overall=dict(correct=3, measured=4, pending=2, accuracy=75), leagues={})))
        elif path.endswith('/predictions'): route.fulfill(json=dict(predictions=records))
        else: route.fulfill(status=404)
    page.route('**/api/v1/**',intercept)
    try:
        page.goto(BASE+'/mac-analisti?mac=demo')
        expect(page.get_by_text('10.000 skor simülasyonu')).to_be_visible(timeout=18000)
        expect(page.get_by_text("V10 · Sezon modeli")).to_be_visible()
        cards=page.locator('[data-archive-market]')
        expect(cards).to_have_count(18)
        for key,text in [('1x2','4/5 doğru · %80'),('o15','%70'),('o25','%40'),('o35','%20'),('btts','%40'),('half_goals0','%75'),('corners9','Yetersiz veri')]:
            card=page.locator(f'[data-archive-market="{key}"]')
            expect(card).to_contain_text(text)
            assert card.evaluate('(e)=>e.scrollWidth<=e.clientWidth+2')
        lab=page.locator('[data-archive-lab]')
        for name,content in [('Gol, korner ve kart','İlk yarı gol'),('Benzer maçlar','12 aday'),('Canlı ve oranlar','Oran geçmişi mevcut değil'),('Model testi','Brier')]:
            lab.get_by_role('button',name=name).click()
            expect(lab).to_contain_text(content)
            assert lab.evaluate('(e)=>e.scrollWidth <= e.clientWidth + 2')
        page.goto(BASE+'/')
        links=page.get_by_role('navigation',name='Liglere hızlı erişim')
        expect(links).to_have_count(0)
        original=match.copy()
        logo='https://sports.bzzoiro.com/img/team/111/'
        page.route(logo,lambda route:route.fulfill(content_type='image/svg+xml',
                   body='<svg xmlns="http://www.w3.org/2000/svg" width="16" height="16"><circle cx="8" cy="8" r="6"/></svg>'))
        match.update(home_logo_url=logo,kickoff_time=(now+timedelta(minutes=10)).isoformat())
        sample['metrics']={'Korner':dict(average=0,sample_size=5),'Tüm kartlar':dict(average=4,sample_size=4)}
        projections.append(dict(id='demo',home=names[0],away=names[1],league='en.pl',
                                kickoff=match['kickoff_time'],simulation=info['simulation'],sample=[6,6]))
        page.goto(BASE+'/genel-bakis?lig=en.2')
        expect(page.get_by_text('Home en.2 – Away',exact=True)).to_be_visible(timeout=15000)
        expect(page.get_by_text('3 / 4 ana tahmin',exact=True)).to_be_visible()
        expect(page.locator('#league-title,#sys-title,#rec-title,#bulletin-leagues-title')).to_have_count(0)
        filters=page.get_by_role('region',name='Lig filtresi')
        assert filters.evaluate('(el)=>el.scrollWidth <= el.clientWidth + 2')
        page.get_by_label('Diğer lig ve kupalar').select_option('en.pl')
        expect(page.locator('#featured-title')).to_contain_text('Premier League')
        expect(page.get_by_text('Maç öncesi simülasyon · 10.000 deneme')).to_be_visible()
        expect(page.get_by_text('Ort. korner: 0,0',exact=True)).to_be_visible()
        expect(page.get_by_text('Ort. kart: —',exact=True)).to_be_visible()
        expect(page.locator(f'img[src="{logo}"]').first).to_be_visible()
        assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
        projections.clear()
        match.clear()
        match.update(original)
        sample['metrics']={}
        for k in ['tr.1','nl.1','be.1','en.2']:
            page.locator(f'[data-league-filter="{k}"]').click()
            expect(page.get_by_text('Home '+k+' – Away',exact=True)).to_have_count(1)
            expect(page.get_by_text('Yalnızca fikstür',exact=False).first).to_be_visible()
        match['league_id']='be.1'
        page.reload()
        page.locator('[data-league-filter="be.1"]').click()
        expect(page.locator('[data-league-filter="be.1"]')).to_contain_text('1 maç bültende')
        expect(page.get_by_text('Home be.1 – Away',exact=True)).to_have_count(0)
        extra_rows.append(dict(match,id='added',league_id='tr.1',home_team='Takım B',away_team='Takım C',calendar_fixture=True))
        page.goto(BASE+'/mac-merkezi')
        expect(page.get_by_text('Takım B',exact=True).filter(visible=True).first).to_be_visible(timeout=15000)
        extra_rows.clear()
        point=dict(observed_at=now.isoformat(),provider_last_polled_at=now.isoformat(),
                   odds=dict(home_win=2.13,draw=3.17,away_win=3.88))
        match.update(kickoff_time=(now+timedelta(hours=1)).isoformat(),
                     odds_summary=dict(first=point,latest=point,distinct_polls=1,observations=1))
        for metrics in info['metrics']:
            metrics.update(corners=dict(n=6,total=9.2,own=5,against=4.2,over9=.5),yellow=dict(n=6,total=4,over3=.5),red=dict(n=4))
        info['simulation'].update(home_by_two=1800,away_by_two=1200)
        page.goto(BASE+'/oran-analizi?mac=demo')
        comparison=page.get_by_role('table',name='Maç sonucu model ve piyasa karşılaştırması')
        expect(comparison).to_contain_text('2,13',timeout=15000)
        expect(comparison).to_contain_text('%45,0')
        tabs=page.get_by_role('group',name='Pazarlar')
        for label,value in [('Korner','9,5 üst'),('Sarı Kart','3,5 üst'),('İlk Yarı','0,5 üst'),('Handikap','Ev −1,5 handikap'),('Muhtemel Skor','Muhtemel skorlar')]:
            tabs.get_by_role('button',name=label,exact=True).click()
            expect(page.get_by_text(value,exact=True).first).to_be_visible()
        expect(tabs.get_by_role('button',name='Kırmızı Kart')).to_have_count(0)
        match.update(calendar_model=info['season_model'])
        page.goto(BASE+'/')
        expect(page.get_by_text('%45',exact=True).first).to_be_visible(timeout=15000)
        assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
        import json
        page.goto((ROOT.parent/"backend/app/analysis/v10_admin.html").as_uri())
        example=dict(period="all",market="1X2",n=450,hits=225,misses=225,accuracy_pct=50,
                     brier=.6,skill_pct=1,trend=[dict(through=day,n=450,skill_pct=1)])
        doc=dict(mode="retrospective_only",before=day,coverage={},
                 comparison=[dict(example,model=k) for k in ("original","candidate")])
        page.locator("input").set_input_files(dict(name="sample.json",mimeType="application/json",
                                                     buffer=json.dumps(doc).encode()))
        expect(page.locator("#plot i")).to_have_count(1)
        assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
        page.locator("#clear").click()
        expect(page.locator("main")).to_be_empty()
        print('V93 calendar' ,width,'PASS')
        print('V9 UI',width,'PASS')
    finally: context.close()

def main():
    env={**os.environ,"PORT":"3115","HOSTNAME":"127.0.0.1"}
    process=subprocess.Popen(["node",".next/standalone/server.js"],cwd=ROOT,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    try:
        for _ in range(80):
            try:
                with urlopen(BASE+"/mac-analisti",timeout=2) as r:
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
