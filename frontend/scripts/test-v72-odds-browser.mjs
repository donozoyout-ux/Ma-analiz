// Synthetic, localhost-only V7.2 regression. Never accesses production R2.
import assert from 'node:assert/strict'
import { createServer } from 'node:http'
import { spawn } from 'node:child_process'
import { mkdtemp, readFile, writeFile, mkdir, rm } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
const sleep = ms => new Promise(r=>setTimeout(r,ms))
const date = new Date().toLocaleDateString('sv-SE',{timeZone:'Europe/Istanbul'})
const first={id:'fixture-one',date,league_id:'de.bl1',league_name:'Bundesliga',status:'SCHEDULED',kickoff_time:date+'T20:00:00Z',home_team:'Sentetik Ev',away_team:'Sentetik Dep'}
const second={...first,id:'fixture-two',home_team:'Test Ev 2',away_team:'Test Dep 2'}
const sample={form:{matches:5,form:['W','D','L','W','W'],wins:3},metrics:{'Atılan gol':{average:2,sample_size:5},'Yenilen gol':{average:1,sample_size:5},'Korner':{average:0,sample_size:5}}}
const card=(key,title,labels,values)=>({key,title,labels,values,samples:[20,19],model:'Sentetik test modeli'})
const cards=[card('1x2','Maç sonucu',['1','X','2'],[0.5,0.25,0.25]),
  card('o25','Gol · 2,5',['Alt','Üst'],[0.4,0.6]),
  card('cornersNone','Toplam korner · 9,5',['Alt','Üst'],null),
  card('scores','Muhtemel skorlar',['1–0','Diğer'],[0.2,0.8])]
let reportRequests=0
let marketEnabled=false
let listEnabled=false
let liveEnabled=false
let summaryRequests=0
const mock=createServer((req,res)=>{
  const u=new URL(req.url,'http://127.0.0.1')
  let body={}
  if(req.method!=='GET' && req.method!=='HEAD'){res.writeHead(405).end();return}
  if(u.pathname.endsWith('/fixtures/daily')){
    const show=u.searchParams.get('odds')==='true'
    if(show)summaryRequests++
    const t0=new Date(Date.parse(first.kickoff_time)-36*3600000).toISOString(),t1=new Date(Date.parse(first.kickoff_time)-24*3600000).toISOString()
    const p0={observed_at:t0,provider_last_polled_at:t0,odds:{home_win:2,draw:3.5,away_win:4,under_25_goals:1.9,over_25_goals:2.1,btts_yes:1.9,btts_no:2}}
    const p1={observed_at:t1,provider_last_polled_at:t1,odds:{home_win:1.8,draw:3.5,away_win:4.4,under_25_goals:1.8,over_25_goals:2.2,btts_yes:null,btts_no:2.2}}
    body={matches:u.searchParams.get('day')===date?(show&&listEnabled?[{...first,odds_summary:{first:p0,latest:p1,observations:2,distinct_polls:2}},{...second,odds_summary:{first:p0,latest:p0,observations:1,distinct_polls:1}}]:[liveEnabled?{...first,status:'2ND_HALF',score:[0,1],live_score_status:'OBSERVED',live_score_observed_at:new Date().toISOString()}:first,second]):[],...(show?{odds_status:listEnabled?'AVAILABLE':'NO_PIN'}:{})}
  }
  else if(u.pathname.endsWith('/h2h')){
    const empty={avg:null,total:null,samples:0}
    const w={played:0,team_a_wins:0,team_b_wins:0,draws:0,over_15:0,over_25:0,over_35:0,
      btts:0,goals_for:0,goals_against:0,referee_samples:0,referees:[],
      corners:empty,first_half_corners:empty,yellow_cards:empty,red_cards:empty}
    const populated=u.searchParams.get('match_id')===first.id&&u.searchParams.get('venue')!=='away'
    const row={date:'2025-01-01',kickoff_utc:'2025-01-01T12:00:00Z',home_team:first.home_team,away_team:first.away_team,
      home_score:2,away_score:1,venue:'home',competition:'de.bl1',season:'2024-2025',referee:null}
    const stats={...w,played:1,team_a_wins:1,goals_for:2,goals_against:1,avg_goals_for:2,avg_goals_against:1,
      over_15:1,over_25:1,btts:1,corners:{avg:0,total:0,samples:1}}
    const selected=populated?stats:w
    body={team_a:{name:u.searchParams.get('home_team')},team_b:{name:u.searchParams.get('away_team')},
      windows:{all:selected,5:selected,10:selected,20:selected},matches:populated?[row]:[],total_h2h:populated?1:0,note:'Sentetik test'}
  }
  else if(u.pathname.endsWith('/v751/history-coverage'))body={status:'MANIFEST_VERIFIED',base_matches:6339,additional_score_matches:67240,total_matches:73579,full_technical_matches:5291,training:false,publishable:false,league_seasons:[...Array.from({length:177},(_,i)=>({league:i===0?'en.pl':'test.'+i,season:'2000-2001',matches:i===176?360:380,source:'score_only'})),...Array.from({length:23},(_,i)=>({league:i===0?'de.bl1':'base.'+i,season:'2025-2026',matches:i===22?289:275,source:'base'}))]}
  else if(u.pathname.endsWith('/local-archive'))body={items:[],partitions:[{league:'de.bl1',season:'2025-2026',updated:date+'T10:00:00Z',counts:{regulation:308,corners:308,yellow_cards:308,red_cards:308,first_half_corners:308}},{league:'es.1',season:'2025-2026',updated:date+'T10:00:00Z',counts:{regulation:380,corners:380,yellow_cards:380,red_cards:380,first_half_corners:380}}],manifest:'test'}
  else if(u.pathname.includes('/local-archive/')){
    reportRequests++
    const f=u.pathname.endsWith(first.id)?first:second
    body={id:f.id,teams:[f.home_team,f.away_team].map((name,i)=>({name,logo_url:f.id===first.id?`https://sports.bzzoiro.com/img/team/${101+i}/`:i===0?"https://sports.bzzoiro.com/img/team/103/":"https://invalid.example/logo.png",samples:Object.fromEntries(['all','home','away'].flatMap(v=>[5,10,20].map(n=>[v+'-'+n,sample])))})),
      analysis:f.id===first.id?{cards,notes:[],elo:[1500,1500],created_at:date+'T01:00:00Z',model_version:'TEST_ONLY'}:null}
    if(marketEnabled&&f.id===first.id){const times=[new Date(Date.parse(first.kickoff_time)-36*3600000).toISOString(),new Date(Date.parse(first.kickoff_time)-24*3600000).toISOString()];body.odds_history={status:'AVAILABLE',source:'bzzoiro_consensus',kickoff:first.kickoff_time,observations:times.map((t,i)=>({observed_at:t,provider_last_polled_at:t,odds:{home_win:i?1.8:2,draw:3.5,away_win:4,under_25_goals:1.9,over_25_goals:2.1}}))}}
  } else if(u.pathname.endsWith('/predictions'))body={predictions:[],status:'EXPERIMENTAL'}
  else if(u.pathname.endsWith('/health'))body={status:'ok'}
  res.writeHead(200,{'content-type':'application/json'}).end(JSON.stringify(body))
})
await new Promise((r,j)=>{mock.once('error',j);mock.listen(8000,'127.0.0.1',r)})
const app=spawn(process.execPath,['.next/standalone/server.js'],{env:{...process.env,HOSTNAME:'127.0.0.1',PORT:'3106'},stdio:'inherit'})
const profile=await mkdtemp(join(tmpdir(),'v72-odds-'))
let chrome,socket
try{
  let ready=false
  for(let i=0;i<100;i++){try{ready=(await fetch('http://127.0.0.1:3106/oran-analizi')).ok;if(ready)break}catch{}await sleep(200)}
  assert.ok(ready,'local standalone did not start')
  chrome=spawn(process.env.CHROME_PATH||'google-chrome',['--headless=new','--no-sandbox','--disable-dev-shm-usage','--remote-debugging-port=0','--user-data-dir='+profile,'about:blank'],{stdio:['ignore','ignore','inherit']})
  let port
  for(let i=0;i<300;i++){try{port=Number((await readFile(join(profile,'DevToolsActivePort'),'utf8')).split('\n')[0]);break}catch{}await sleep(100)}
  assert.ok(port,'browser did not start')
  const list=await (await fetch('http://127.0.0.1:'+port+'/json/list')).json()
  socket=new WebSocket(list.find(t=>t.type==='page').webSocketDebuggerUrl)
  await new Promise((r,j)=>{socket.addEventListener('open',r,{once:true});socket.addEventListener('error',j,{once:true})})
  const pending=new Map();let id=0;const errors=[]
  socket.addEventListener('message',e=>{const m=JSON.parse(e.data)
    if(m.method==='Runtime.exceptionThrown')errors.push(m.params.exceptionDetails.text)
    if(m.id&&pending.has(m.id)){const {r,j,t}=pending.get(m.id);clearTimeout(t);pending.delete(m.id);m.error?j(Error(m.error.message)):r(m.result)}
  })
  const call=(method,params={})=>new Promise((r,j)=>{const i=++id;const t=setTimeout(()=>{pending.delete(i);j(Error(method+' timed out'))},15000);pending.set(i,{r,j,t});socket.send(JSON.stringify({id:i,method,params}))})
  const evaluate=async expression=>{const v=await call('Runtime.evaluate',{expression,returnByValue:true,awaitPromise:true});if(v.exceptionDetails)throw Error(v.exceptionDetails.exception?.description||v.exceptionDetails.text);return v.result.value}
  const wait=async expression=>{for(let i=0;i<180;i++){try{if(await evaluate('Boolean(document.body && ('+expression+'))'))return}catch(e){if(!/Execution context was destroyed|Cannot find context|Cannot find default execution context/i.test(String(e)))throw e}await sleep(100)}throw Error('Expected '+expression)}
  const click=async label=>evaluate('[...document.querySelectorAll("button")].find(x=>x.textContent.trim()==='+JSON.stringify(label)+').click()')
  await call('Page.enable');await call('Runtime.enable')
  // Synthetic SVG only; never call the live image provider.
  const logoSvg=Buffer.from('<svg xmlns="http://www.w3.org/2000/svg" width="48" height="48"><rect x="4" y="4" width="40" height="40" rx="6" fill="#24806e"/></svg>').toString('base64')
  socket.addEventListener('message',e=>{
    const m=JSON.parse(e.data)
    if(m.method!=='Fetch.requestPaused')return
    const {requestId,request}=m.params
    const ok=/\/team\/10[12]\/$/.test(request.url)
    call('Fetch.fulfillRequest',{requestId,responseCode:ok?200:404,responseHeaders:[{name:'Content-Type',value:'image/svg+xml'}],body:ok?logoSvg:''}).catch(err=>errors.push(String(err)))
  })
  await call('Fetch.enable',{patterns:[{urlPattern:'https://sports.bzzoiro.com/img/team/*'},{urlPattern:'https://invalid.example/*'}]})

  await mkdir('reports/v72-odds',{recursive:true})
  for(const width of [390,768,1440]){
    await call('Emulation.setDeviceMetricsOverride',{width,height:950,deviceScaleFactor:1,mobile:false})
    marketEnabled=false
    listEnabled=false
    const beforeList=reportRequests
    await call('Page.navigate',{url:'http://127.0.0.1:3106/oran-analizi/maclar'})
    await wait('document.querySelectorAll("[data-fixture-id]").length===2')
    assert.equal(await evaluate('document.querySelector("[data-v74-fixtures]").innerText.includes("Sentetik Ev") && document.querySelector("[data-v74-fixtures]").innerText.includes("Test Ev 2")'),true)
    assert.equal(await evaluate('document.body.innerText.includes("Oran hareketi verisi yok")'),true)
    assert.equal(await evaluate('document.querySelectorAll("[aria-label$=\\": piyasa verisi yok\\"]").length===6'),true)
    assert.equal(await evaluate('document.documentElement.scrollWidth <= innerWidth+1'),true,'odds fixture overflow '+width+' '+JSON.stringify(await evaluate('({viewport:innerWidth,scroll:document.documentElement.scrollWidth,overflow:[...document.querySelectorAll("main, main section, main div")].filter(e=>e.getBoundingClientRect().right>innerWidth+1 && getComputedStyle(e).overflowX==="visible").slice(0,8).map(e=>({tag:e.tagName,cls:e.className,width:e.getBoundingClientRect().width}))})')))
    await click('Alt / Üst 2,5')
    await wait('document.querySelectorAll("[aria-label$=\\": piyasa verisi yok\\"]").length===4')
    await click('Karşılıklı Gol')
    await wait('[...document.querySelectorAll("button")].some(b=>b.textContent.trim()==="Karşılıklı Gol" && b.getAttribute("aria-pressed")==="true") && [...document.querySelectorAll("[data-v74-fixtures] [aria-label]")].filter(e=>e.getAttribute("aria-label")==="Var: piyasa verisi yok").length===2 && [...document.querySelectorAll("[data-v74-fixtures] [aria-label]")].filter(e=>e.getAttribute("aria-label")==="Yok: piyasa verisi yok").length===2')
    await evaluate('[...document.querySelectorAll("button")].find(b=>b.textContent.includes("Yarın ·")).click()')
    await wait('document.body.innerText.includes("Seçilen tarih ve ligde maç bulunamadı.")')
    await evaluate('[...document.querySelectorAll("button")].find(b=>b.textContent.includes("Bugün ·")).click()')
    await wait('document.querySelectorAll("[data-fixture-id]").length===2')
    assert.equal(reportRequests,beforeList,'list triggered per-fixture analysis requests')
    const listshot=await call('Page.captureScreenshot',{format:'png'})
    await writeFile('reports/v72-odds/v74-list-'+width+'.png',Buffer.from(listshot.data,'base64'))
    await evaluate('document.querySelector("[data-fixture-id=fixture-two] a").click()')
    await wait('location.pathname==="/oran-analizi" && document.body.innerText.includes("Test Ev 2") && document.body.innerText.includes("Bu pazar için veri yok")')
    await call('Page.navigate',{url:'http://127.0.0.1:3106/oran-analizi?mac=unknown-fixture'})
    await wait('document.body.innerText.includes("Seçilen maç bulunamadı")')
    const beforeDefault=reportRequests
    await call('Page.navigate',{url:'http://127.0.0.1:3106/oran-analizi'})
    await wait('location.pathname==="/oran-analizi/maclar" && document.querySelectorAll("[data-fixture-id]").length===2')
    assert.equal(reportRequests,beforeDefault,'default odds route must not load a match report')
    await evaluate('document.querySelector("[data-fixture-id=fixture-one] a").click()')
    await wait('document.body.innerText.includes("Sentetik Ev")&&document.body.innerText.includes("2,00")')
    assert.equal(await evaluate('document.documentElement.scrollWidth <= innerWidth+1'),true,'horizontal page overflow '+width)
    assert.equal(await evaluate('document.body.innerText.includes("Oran geçmişi mevcut değil")&&document.body.innerText.includes("Eşdeğer piyasa verisi olmadığından")'),true)
    await evaluate('(()=>{const e=document.createElement("div");e.textContent="SENTETİK TEST — GERÇEK MAÇ DEĞİL";e.style.cssText="position:fixed;bottom:8px;right:8px;background:#111;color:#fff;padding:6px;z-index:9999";document.body.append(e)})()')
    const shot=await call('Page.captureScreenshot',{format:'png'})
    await writeFile('reports/v72-odds/'+width+'.png',Buffer.from(shot.data,'base64'))
    await wait('document.querySelector("[data-h2h-panel]")?.innerText.includes("Geçmiş karşılaşmalar (1)")')
    const panel='document.querySelector("[data-h2h-panel]")'
    assert.equal(await evaluate(panel+'.innerText.includes("Galibiyet") && '+panel+'.innerText.includes("%100")'),true)
    assert.equal(await evaluate(panel+'.innerText.includes("Korner ort.") && '+panel+'.innerText.includes("0")'),true)
    const selectH2H=async(label,value)=>evaluate('(()=>{const s=document.querySelector('+JSON.stringify('select[aria-label="'+label+'"]')+');s.value='+JSON.stringify(value)+';s.dispatchEvent(new Event("change",{bubbles:true}))})()')
    await selectH2H('H2H saha','away')
    await wait(panel+'?.innerText.includes("Filtreye uyan geçmiş karşılaşma bulunamadı")')
    assert.equal(await evaluate('document.querySelector(\'select[aria-label="H2H sezon"]\').options.length===2'),true,'filter options lost')
    await selectH2H('H2H saha','all')
    await selectH2H('H2H zaman aralığı','5')
    await wait(panel+'?.innerText.includes("Son 5 · 1 karşılaşma")')
    await click('Gol');await wait('document.body.innerText.includes("Gol · 2,5")')
    await click('Korner');await wait('document.body.innerText.includes("Model verisi yetersiz")')
    await click('Muhtemel Skor');await wait('document.body.innerText.includes("tek bir skor oranı değildir")')
    await evaluate('(()=>{const s=[...document.querySelectorAll("select")].find(x=>[...x.options].some(o=>o.value==="fixture-two"));s.value="fixture-two";s.dispatchEvent(new Event("change",{bubbles:true}))})()')
    await wait('document.body.innerText.includes("Test Ev 2")&&document.body.innerText.includes("Bu pazar için veri yok")')
    assert.equal(await evaluate('!document.body.innerText.includes("tek bir skor oranı değildir")'),true,'stale model after match change')
    await call('Page.navigate',{url:'http://127.0.0.1:3106/mac-analisti'})
    await wait('document.querySelector("[data-h2h-panel]")?.innerText.includes("Geçmiş karşılaşmalar (1)")')
    await wait('document.querySelector("[data-v73-insights]")?.innerText.includes("Son 5 maçta 3 galibiyet")')
    assert.equal(await evaluate('document.querySelector("[data-v73-insights]").innerText.includes("Kayıtlı rakip gücü") && document.querySelector("[data-v73-insights]").innerText.includes("İlk yarı korner · Yetersiz veri")'),true)
    assert.equal(await evaluate('document.documentElement.scrollWidth <= innerWidth+1'),true,'H2H page overflow '+width)
    await evaluate('document.querySelector("[data-h2h-panel]").scrollIntoView({block:"start"})')
    await sleep(500)
    const h2h=await call('Page.captureScreenshot',{format:'png'})
    await writeFile('reports/v72-odds/h2h-'+width+'.png',Buffer.from(h2h.data,'base64'))

    await evaluate('window.scrollTo(0,0)')
    await wait('document.querySelectorAll("[data-team-badge=xl] img").length===2 && [...document.querySelectorAll("[data-team-badge=xl] img")].every(i=>i.naturalWidth>1)')
    assert.equal(await evaluate('[...document.querySelectorAll("[data-team-badge=xl]")].every(e=>e.getBoundingClientRect().width === (innerWidth<768?60:64))'),true,'detail logo size')
    const detailLogo=await call('Page.captureScreenshot',{format:'png'})
    await writeFile('reports/v72-odds/v744-detail-'+width+'.png',Buffer.from(detailLogo.data,'base64'))
    liveEnabled=true
    await call('Page.navigate',{url:'http://127.0.0.1:3106/genel-bakis'})
    await wait('document.querySelectorAll("[aria-labelledby=featured-title] [data-team-badge=md]").length===4')
    await evaluate('document.querySelector("[aria-labelledby=featured-title]").scrollIntoView({block:"start"})')
    await wait('[...document.querySelectorAll("[aria-labelledby=featured-title] [data-team-badge=md] img")].length===2 && [...document.querySelectorAll("[aria-labelledby=featured-title] [data-team-badge=md] img")].every(i=>i.naturalWidth>1)')
    assert.equal(await evaluate('[...document.querySelectorAll("[aria-labelledby=featured-title] [data-team-badge=md]")].every(e=>e.getBoundingClientRect().width===32)'),true,'overview logo size')
    assert.equal(await evaluate('document.querySelector("[aria-labelledby=featured-title] [title=\\"Test Ev 2\\"]").textContent.trim().length>0 && document.querySelector("[aria-labelledby=featured-title] [title=\\"Test Dep 2\\"] img")===null'),true,'missing or disallowed image fallback')
    assert.equal(await evaluate('document.documentElement.scrollWidth<=innerWidth+1'),true,'overview overflow')
    const overviewLogo=await call('Page.captureScreenshot',{format:'png'})
    await writeFile('reports/v72-odds/v744-overview-'+width+'.png',Buffer.from(overviewLogo.data,'base64'))
    console.log('V744_LOGOS_BROWSER_PASS',width)
    await wait('document.querySelector("[aria-label=\\"Tarihsel arşiv kapsamı\\"]")?.innerText.includes("73.579")')
    assert.equal(await evaluate('document.querySelector("[aria-label=\\"Tarihsel arşiv kapsamı\\"]").innerText.includes("67.240") && document.querySelector("[aria-label=\\"Tarihsel arşiv kapsamı\\"]").innerText.includes("5.291")'),true)
    assert.equal(await evaluate('document.documentElement.scrollWidth<=innerWidth+1'),true,'coverage overflow')
    console.log('V751_COVERAGE_BROWSER_PASS',width)
    await wait('document.querySelectorAll("[data-league-filter]").length===10')
    assert.equal(await evaluate('document.querySelector("[data-league-filter=\\\"es.1\\\"]").innerText.includes("Fikstür doğrulanmadı")'),true)
    await evaluate('document.querySelector("[data-league-filter=\\\"es.1\\\"]").click()')
    await wait('document.querySelector("[aria-labelledby=featured-title]").innerText.includes("Fikstür doğrulanmadı")')
    await evaluate('document.querySelector("[data-league-filter=\\\"de.bl1\\\"]").click()')
    await wait('document.querySelectorAll("[aria-labelledby=featured-title] [data-team-badge=md]").length===4')
    await click('Tüm maçlar')
    await wait('document.querySelector("#featured-title").innerText.includes("tüm bülten")')
    await wait('document.querySelector("[aria-labelledby=featured-title]").innerText.includes("Canlı")')
    assert.equal(await evaluate('[...document.querySelectorAll("[aria-labelledby=featured-title] [data-match-score]")].map(e=>e.textContent).join(",")'), '0,1')
    liveEnabled=false
    console.log('V781_LIVE_SCORE_BROWSER_PASS',width)
    console.log('V752_LEAGUES_BROWSER_PASS',width)
    await call('Page.navigate',{url:'http://127.0.0.1:3106/arsiv'})
    await wait('document.querySelector("[data-v76-scope]")?.innerText.includes("73.579")')
    assert.equal(await evaluate('document.querySelectorAll("[data-v76-season-row]").length===200'),true)
    await evaluate('(()=>{const s=document.querySelector("[aria-label=\\\"Arşiv ligi\\\"]");s.value="en.pl";s.dispatchEvent(new Event("change",{bubbles:true}))})()')
    await wait('document.querySelectorAll("[data-v76-season-row]").length===1')
    assert.equal(await evaluate('document.querySelector("[data-v76-season-row]").innerText.includes("2000-2001")'),true)
    assert.equal(await evaluate('document.documentElement.scrollWidth<=innerWidth+1'),true,'historical scope overflow')
    console.log('V76_SCOPE_BROWSER_PASS',width)
    marketEnabled=true
    await call('Page.navigate',{url:'http://127.0.0.1:3106/oran-analizi?mac=fixture-one'})
    await wait('document.querySelector("[data-consensus-history]")?.innerText.includes("2 gözlem")')
    assert.equal(await evaluate('document.querySelector("[data-consensus-history] svg")?.querySelectorAll("circle").length===6'),true)
    assert.equal(await evaluate('[...document.querySelectorAll("th")].some(e=>e.textContent.trim()==="Normalize piyasa")'),true,'normalized market column missing')
    assert.equal(await evaluate('[...document.querySelectorAll("td")].some(e=>e.textContent.trim()==="1,80")'),true,'last observed quote missing')
    assert.equal(await evaluate('[...document.querySelectorAll("td")].some(e=>e.textContent.trim()==="%50,9")'),true,'normalized home probability missing')
    assert.equal(await evaluate('document.body.textContent.includes("Toplam olasılık farkının yarısı")'),true,'same-market comparison missing')
    await click('6 saat')
    await wait('document.querySelector("[data-consensus-history]")?.innerText.includes("1 gözlem")')
    assert.equal(await evaluate('document.querySelector("[data-consensus-history] svg")?.querySelectorAll("circle").length===3'),true)
    assert.equal(await evaluate('document.documentElement.scrollWidth <= innerWidth+1'),true,'consensus chart overflow '+width)
    const chart=await call('Page.captureScreenshot',{format:'png'})
    await writeFile('reports/v72-odds/v741-chart-'+width+'.png',Buffer.from(chart.data,'base64'))
    listEnabled=true
    const beforeSummary=summaryRequests,beforeReports=reportRequests
    await call('Page.navigate',{url:'http://127.0.0.1:3106/oran-analizi/maclar'})
    await wait('document.querySelector("[data-fixture-id=fixture-one]")?.innerText.includes("1,80") && document.querySelectorAll("[data-odds-movers] a").length===2')
    assert.equal(await evaluate('document.querySelector("[data-fixture-id=fixture-two]").innerText.includes("1 gözlem")'),true)
    assert.equal(await evaluate('document.querySelector("[data-odds-movers=\\"En çok düşen oranlar\\"]").innerText.includes("-10,00%")'),true)
    assert.equal(await evaluate('document.querySelector("[data-odds-movers=\\"En çok yükselen oranlar\\"]").innerText.includes("+10,00%")'),true)
    await click('Karşılıklı Gol')
    await wait('document.querySelectorAll("[data-odds-movers] a").length===1')
    assert.equal(await evaluate('document.documentElement.scrollWidth <= innerWidth+1'),true,'populated list overflow '+width)
    assert.equal(reportRequests,beforeReports,'list must not load reports')
    assert.ok(summaryRequests-beforeSummary<=2,'summary requests exceeded two days')
    const moversShot=await call('Page.captureScreenshot',{format:'png'})
    await writeFile('reports/v72-odds/v742-movers-'+width+'.png',Buffer.from(moversShot.data,'base64'))
    console.log('V742_LIST_BROWSER_PASS',width)
    console.log('V741_ODDS_BROWSER_PASS',width)
    console.log('V723_H2H_BROWSER_PASS',width)
  }
  assert.deepEqual(errors,[],'browser exceptions')
}finally{socket?.close();chrome?.kill();app.kill();mock.close();await rm(profile,{recursive:true,force:true}).catch(()=>{})}
