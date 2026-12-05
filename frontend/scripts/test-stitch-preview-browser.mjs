// Local production UI only. All API responses are intercepted test fixtures.
// This runner cannot open a production origin or reach a real backend/R2.
import { spawn } from 'node:child_process';
import { mkdtemp, readFile, writeFile, mkdir, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { resolve, join, basename } from 'node:path';
import assert from 'node:assert/strict';
import {fixture,clock,uid} from './fixtures/premium-pages.mjs';
const base = new URL(process.argv[2] || 'http://127.0.0.1:3106');
if (base.protocol !== 'http:' || !['127.0.0.1','localhost'].includes(base.hostname) || base.username || base.password || base.pathname !== '/' || base.search || base.hash) throw Error('LOCAL_ORIGIN_REQUIRED');
const output = resolve(process.argv[3] || 'reports/premium-white-3d');
const chrome = process.env.CHROME_PATH || 'C:/Program Files/Google/Chrome/Application/chrome.exe';
const profile = await mkdtemp(join(tmpdir(),'ma-premium-'));
await mkdir(output,{recursive:true});
const child = spawn(chrome,['--headless=new','--no-first-run','--no-default-browser-check','--no-sandbox','--disable-dev-shm-usage','--remote-debugging-port=0',`--user-data-dir=${profile}`,'about:blank'],{windowsHide:true,stdio:'ignore'});
const sleep = ms => new Promise(resolve=>setTimeout(resolve,ms));
let socket, mode='empty', apiReads=0;
const checks=[], errors=[];
const day = new Intl.DateTimeFormat('sv-SE',{timeZone:'Europe/Istanbul'}).format(new Date());
// Deliberately unmistakable synthetic identities. Never inserted into the app or storage.
const matches = [
 {id:'11111111-1111-4111-8111-111111111111',home_team:'Test Ev Takımı',away_team:'Test Konuk Takımı',league_name:'Sentetik Test Ligi',start_time:`${day}T10:00:00Z`,status:'FINISHED',analysis_summary:null,result:{home_score:0,away_score:0,status:'FINAL',verified_at:`${day}T13:00:00Z`}},
 {id:'22222222-2222-4222-8222-222222222222',home_team:'Uzun İsimli Test Takımı',away_team:'Diğer Test Takımı',league_name:'İkinci Test Ligi',start_time:`${day}T18:00:00Z`,status:'SCHEDULED',analysis_summary:null,result:null},
];
try {
 let port;
 for(let n=0;n<300;n++){try{port=Number((await readFile(join(profile,'DevToolsActivePort'),'utf8')).split('\n')[0]);break;}catch{await sleep(100);}}
 assert.ok(port,'HEADLESS_BROWSER_NOT_READY');
 const tabs=await (await fetch(`http://127.0.0.1:${port}/json/list`)).json();
 socket=new WebSocket(tabs.find(tab=>tab.type==='page').webSocketDebuggerUrl);
 await new Promise((resolve,reject)=>{socket.addEventListener('open',resolve,{once:true});socket.addEventListener('error',reject,{once:true});});
 let id=0; const pending=new Map();
 const call=(method,params={})=>new Promise((resolve,reject)=>{
  const next=++id;const timer=setTimeout(()=>{pending.delete(next);reject(Error(`BROWSER_TIMEOUT:${method}`));},20000);
  pending.set(next,{resolve,reject,timer}); socket.send(JSON.stringify({id:next,method,params}));
 });
 socket.addEventListener('message',event=>{
  const message=JSON.parse(event.data);
  if(message.id && pending.has(message.id)) {
   const entry=pending.get(message.id); clearTimeout(entry.timer); pending.delete(message.id);
   message.error ? entry.reject(Error(`BROWSER_COMMAND_FAILED:${message.error.message}`)) : entry.resolve(message.result);
  }
  if(message.method==='Runtime.exceptionThrown') errors.push('UNHANDLED_BROWSER_EXCEPTION');
  if(message.method==='Fetch.requestPaused') void intercept(message.params).catch(err=>{ const detail=String(err); if (/Invalid InterceptionId|No resource with given identifier|Invalid requestId|Request with given id does not exist/i.test(detail)) return; errors.push('INTERCEPTION_FAILED:'+detail); });
 });
 async function intercept({requestId,request}) {
  const url=new URL(request.url);
  if(url.origin!==base.origin || request.method!=='GET') {
   errors.push('BLOCKED_NONLOCAL_OR_NON_GET'); await call('Fetch.failRequest',{requestId,errorReason:'BlockedByClient'});return;
  }
  if(url.pathname.startsWith('/api/')) {
   apiReads++;
   const payload=mode==='invalid' && (url.pathname==='/api/v1/bundesliga/team-performance'||url.pathname==='/api/v1/league/performance/team-performance') ? {body:{team:'SENTETIK',played:1,form:[],warnings:[],wins:-1}} : fixture(url,mode);
   await call('Fetch.fulfillRequest',{requestId,responseCode:payload.status||200,responseHeaders:[{name:'content-type',value:'application/json'},{name:'cache-control',value:'no-store'}],body:Buffer.from(JSON.stringify(payload.body)).toString('base64')});return;
  }
  await call('Fetch.continueRequest',{requestId});
 }
 const evaluate=async expression=>{
  const response=await call('Runtime.evaluate',{expression,returnByValue:true,awaitPromise:true});
  if(response.exceptionDetails) throw Error(`EVALUATION_FAILED:${expression.slice(0,100)}`);
  return response.result.value;
 };
 const wait=async expression=>{for(let n=0;n<100;n++){if(await evaluate(expression))return;await sleep(100);}throw Error(`EXPECTATION_NOT_MET:${expression}`);};
 const check=async (name,expression)=>{assert.equal(await evaluate(expression),true,name); checks.push(name);};
 const shot=async (name,full=false)=>{
  const params={format:'png',captureBeyondViewport:full};
  if(full) {const {cssContentSize}=await call('Page.getLayoutMetrics');params.clip={x:0,y:0,width:cssContentSize.width,height:cssContentSize.height,scale:1};}
  const image=await call('Page.captureScreenshot',params); await writeFile(join(output,name),Buffer.from(image.data,'base64'));
 };

 await call('Page.enable'); await call('Runtime.enable'); await call('Network.enable');
 await call('Fetch.enable',{patterns:[{urlPattern:'*'}]});
 await call('Page.addScriptToEvaluateOnNewDocument',{source:`{const D=Date,t=${Date.parse(clock)};globalThis.Date=class extends D{constructor(...args){super(...(args.length?args:[t]));}static now(){return t}}}`});
 mode='fixture';
 for (const width of [360,390,1280,1440]) {
  await call('Emulation.setDeviceMetricsOverride',{width,height:900,deviceScaleFactor:1,mobile:width<700});
  await call('Emulation.setTouchEmulationEnabled',{enabled:width<700});
  await call('Page.navigate',{url:new URL('/stitch-preview',base).href});
  await wait(`document.readyState==='complete' && !!document.querySelector('.stitch-stage')`);
  for (let i=0;i<6;i++) {
   const selector=width<700?(i<4?`.stitch-preview-bottom-nav button:nth-child(${i+1})`:`.stitch-preview-context button:nth-child(${i-3})`):`.stitch-preview-nav button:nth-child(${i+1})`;
   await evaluate(`document.querySelector('${selector}').click()`);
   await wait(`document.activeElement.id==='stitch-content'`); await sleep(250);
   await check(`no_overflow_${width}_${i}`,`document.documentElement.scrollWidth<=innerWidth`);
   await check(`one_main_${width}_${i}`,`document.querySelectorAll('main').length===1`);
   if(i===2) {
    await wait(`!!document.querySelector('.stitch-prediction-card')`);
    await check(`ai_cards_from_source_${width}`,`document.querySelector('.stitch-prediction-card').textContent.includes('SENTETİK Ev Takımı') && document.querySelector('.stitch-prediction-card').textContent.includes('SENTETİK Konuk Takımı')`);
    await check(`ai_cards_no_fabricated_evidence_${width}`,`document.querySelector('.stitch-prediction-card').textContent.includes('Doğrulanmamış') && document.querySelector('.stitch-prediction-card').textContent.includes('oran gösterilmez') && !document.querySelector('.stitch-prediction-card').textContent.includes('%')`);
    await check(`ai_compact_filter_aria_${width}`,`document.querySelectorAll('.stitch-prediction-quick-filters button').length===3 && document.querySelector('.stitch-prediction-quick-filters button[aria-pressed="true"]').textContent==='Tümü' && !document.querySelector('.stitch-view-predictions .filter-panel')`);
    await evaluate(`document.querySelector('.stitch-prediction-quick-filters button:last-child').click()`);
    await wait(`!!document.querySelector('.stitch-view-predictions .filter-panel input[type="date"]')`);
    await check(`ai_advanced_filter_opens_${width}`,`document.querySelector('.stitch-prediction-quick-filters button:last-child').getAttribute('aria-expanded')==='true'`);
    await evaluate(`document.querySelector('.stitch-prediction-quick-filters button:last-child').click()`);
    await wait(`!document.querySelector('.stitch-view-predictions .filter-panel')`);
   }
   if(i===3) {
    await wait(`!!document.querySelector('.stitch-analysis-team-bar')`);
    await check(`data_analysis_team_source_${width}`,`document.querySelector('.stitch-analysis-team-bar').textContent.includes('FC Bayern München') && document.querySelector('.stitch-analysis-team-bar').textContent.includes('n = 1')`);
    await check(`three_leagues_in_real_component_${width}`,`document.querySelector('select[aria-label="Analiz ligi"]')?.options.length===3 && document.querySelector('select[aria-label="Analiz ligi"]')?.value==='de.bl1'`);
    await check(`three_seasons_in_real_component_${width}`,`document.querySelector('select[aria-label="Analiz sezonu"]')?.options.length===3 && document.querySelector('select[aria-label="Analiz sezonu"]')?.value==='2026-2027'`);
    await check(`data_analysis_results_${width}`,`document.querySelector('.stitch-analysis-outcome-track').getAttribute('aria-label')==='0 galibiyet, 1 beraberlik, 0 mağlubiyet' && document.querySelector('.stitch-analysis-form-list').textContent.trim()==='B'`);
    await check(`data_analysis_first_${width}`,`document.querySelector('.stitch-team-analysis').getBoundingClientRect().top < document.querySelector('.stitch-analysis-technical').getBoundingClientRect().top && !document.querySelector('.stitch-analysis-technical').open`);
    await check(`data_analysis_no_fabricated_metrics_${width}`,`!document.querySelector('.stitch-team-analysis').textContent.includes('%100 isabet') && document.querySelector('.stitch-team-analysis').textContent.includes('Korner, kart, şut ve oran bu endpoint')`);
    await wait(`!!document.querySelector('[aria-label="Geçici tahmin kayıtları"] table tbody tr')`);
    await check(`unverified_predictions_${width}`,`document.querySelector('[aria-label="Geçici tahmin kayıtları"]').textContent.includes('Doğrulanmamış') || document.querySelector('[aria-label="Geçici tahmin kayıtları"]').textContent.includes('Doğrulanmadı')`);
    await check(`publication_not_invented_${width}`,`document.querySelector('#temporary-predictions').parentElement.textContent.includes('Yayın isabeti') && document.querySelector('#temporary-predictions').parentElement.textContent.includes('—')`);
    await wait(`!!document.querySelector('[aria-label="Geçici kümülatif isabet tablosu"] tbody tr')`);
    await check(`legacy_weighted_sample_${width}`,`document.querySelector('[aria-label="Geçici kümülatif isabet tablosu"] tbody tr').textContent.includes('2') && document.querySelector('[aria-label="Geçici kümülatif isabet tablosu"] tbody tr').textContent.includes('%50.0')`);
   }
   if(width===390||width===1440) await shot(`stitch-${width}-${i}.png`,true);
   if(i===3) {
    await evaluate(`{const e=document.querySelector('select[aria-label="Analiz ligi"]');e.value='en.pl';e.dispatchEvent(new Event('change',{bubbles:true}));}`);
    await wait(`document.querySelector('select[aria-label="Analiz ligi"]').value==='en.pl'`);
    await check(`switch_league_clears_old_team_${width}`,`document.querySelector('#bundesliga-team').value==='' && !document.querySelector('.stitch-analysis-team-bar')`);
    await evaluate(`{const e=document.querySelector('select[aria-label="Analiz sezonu"]');e.value='2025-2026';e.dispatchEvent(new Event('change',{bubbles:true}));}`);
    await wait(`document.querySelector('select[aria-label="Analiz sezonu"]').value==='2025-2026'`);
    await evaluate(`{const e=document.querySelector('#bundesliga-team');Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value').set.call(e,'Arsenal');e.dispatchEvent(new Event('input',{bubbles:true}));}`);
    await wait(`document.querySelector('#bundesliga-team').value==='Arsenal'`);
    await evaluate(`document.querySelector('.stitch-team-filter').requestSubmit()`);
    await wait(`!!document.querySelector('.stitch-analysis-team-bar') && document.querySelector('.stitch-analysis-team-bar').textContent.includes('Arsenal')`);
    await check(`league_season_team_query_success_${width}`,`document.querySelector('.stitch-analysis-scope').textContent.includes('Premier League') && document.querySelector('.stitch-analysis-scope').textContent.includes('2025/2026') && document.querySelector('.stitch-analysis-sample').textContent.includes('n = 1')`);
   }
   if(i===4) await check(`archive_locked_${width}`,`!document.querySelector('select option[value="all"]') || !document.body.innerText.includes('Kayıt kapsamı')`);
  }
  if(width<700) await check(`touch_${width}`,`document.querySelectorAll('.stitch-preview-bottom-nav button').length===4 && [...document.querySelectorAll('.stitch-preview-bottom-nav button')].every(e=>e.getBoundingClientRect().width>=44 && e.getBoundingClientRect().height>=44)`);
 }
 await evaluate(`document.querySelector('.stitch-preview-nav button:nth-child(5)').click()`);
 await wait(`!!document.querySelector('.football-match-card a')`);
 await evaluate(`document.querySelector('.football-match-card a').click()`);
 await wait(`!!document.querySelector('.center-score strong')`);
 await check('detail_real_id_history',`document.body.innerText.includes('SENTETİK Ev Takımı') && document.body.innerText.includes('Doğrulanmış R2 arşivi') && (document.body.innerText.includes('Doğrulanmış oran verisi bulunmuyor.') || document.body.innerText.includes('Bu tarihsel görünümde doğrulanmış oran kaydı sunulmuyor.')) && location.pathname==='/stitch-preview'`);
 await evaluate(`document.querySelector('.stitch-preview-nav button:nth-child(1)').focus()`);
 await call('Input.dispatchKeyEvent',{type:'keyDown',key:' ',code:'Space',windowsVirtualKeyCode:32});
 await call('Input.dispatchKeyEvent',{type:'keyUp',key:' ',code:'Space',windowsVirtualKeyCode:32});
 await wait(`document.activeElement.id==='stitch-content' && document.querySelector('.stitch-preview-nav button:first-child').getAttribute('aria-current')==='page'`);checks.push('keyboard_navigation_focus');
 mode='invalid'; await call('Page.navigate',{url:new URL('/stitch-preview',base).href});
 await wait(`!!document.querySelector('.stitch-preview-nav')`); await evaluate(`document.querySelector('.stitch-preview-nav button:nth-child(4)').click()`);
 await wait(`document.body.innerText.includes('Takım istatistikleri okunamadı')`); checks.push('invalid_stats_rejected');
 mode='error'; await call('Page.navigate',{url:new URL('/stitch-preview',base).href});
 await wait(`!!document.querySelector('.stitch-preview-nav button:nth-child(2)')`); await evaluate(`document.querySelector('.stitch-preview-nav button:nth-child(2)').click()`);
 await wait(`document.body.innerText.includes('Veri kaynağına bağlanılamadı')`);
 await check('error_no_fabricated_data',`!document.querySelector('.football-match-card')`);
 mode='empty';await call('Page.navigate',{url:new URL('/stitch-preview',base).href});
 await wait(`!!document.querySelector('.stitch-preview-nav button:nth-child(2)')`); await evaluate(`document.querySelector('.stitch-preview-nav button:nth-child(2)').click()`);
 await wait(`document.body.innerText.includes('Seçilen filtrelerde maç bulunamadı')`);
 await check('empty_no_fabricated_data',`!document.querySelector('.football-match-card')`);
 await evaluate(`document.querySelector('.stitch-preview-nav button:nth-child(3)').click()`);
 await wait(`document.body.innerText.includes('Bu filtrelerde geçici tahmin kaydı bulunamadı')`);
 await check('empty_prediction_cards_not_invented',`document.querySelectorAll('.stitch-prediction-card').length===0`);
 await call('Emulation.setEmulatedMedia',{features:[{name:'prefers-reduced-motion',value:'reduce'}]});
 await check('reduced_motion',`matchMedia('(prefers-reduced-motion: reduce)').matches`);

 // The actual routes, not merely the preview, must match the Stitch palette.
 mode='fixture';
 await call('Emulation.setEmulatedMedia',{features:[{name:'prefers-reduced-motion',value:'no-preference'}]});
 const actualPages = [
  ['/', '.premium-dashboard'],
  ['/matches', '.match-center'],
  ['/predictions', '.stitch-view-predictions'],
  ['/analysis', '.stitch-view-data-analysis'],
  ['/archive?league=fr.1&season=2025-2026', '.navy-p3-archive-content'],
  [`/matches/${uid}?source=history`, '.match-detail-stack'],
 ];
 for (const width of [390,1440]) {
  await call('Emulation.setDeviceMetricsOverride',{width,height:900,deviceScaleFactor:1,mobile:width<700});
  await call('Emulation.setTouchEmulationEnabled',{enabled:width<700});
  for(let i=0;i<actualPages.length;i++) {
   const [path,selector]=actualPages[i];
   await call('Page.navigate',{url:new URL(path,base).href});
   await wait(`document.readyState==='complete' && !!document.querySelector('.shell.stitch-live')`);
   await wait(`!!document.querySelector('${selector}')`);
   await sleep(300);
   await check(`live_palette_${width}_${i}`, `getComputedStyle(document.querySelector('.shell.stitch-live')).backgroundColor==='rgb(10, 14, 19)' && getComputedStyle(document.querySelector('.shell.stitch-live')).getPropertyValue('--premium-red').trim().toLowerCase()==='#4edea3'`);
    await check(`footer_about_${width}_${i}`, "document.querySelectorAll('.navy-site-footer').length===1 && document.querySelector('#navy-footer-about-title').textContent.includes('Hakkında') && document.querySelector('.navy-site-footer').textContent.includes('Veri şeffaflığı')");
    await check(`footer_below_main_${width}_${i}`, "document.querySelector('main').nextElementSibling?.classList.contains('navy-site-footer')===true");
   await check(`live_actual_route_${width}_${i}`, `location.pathname!=='/stitch-preview' && document.querySelectorAll('main').length===1`);
   await check(`live_no_overflow_${width}_${i}`, `document.documentElement.scrollWidth<=innerWidth`);
   if(width===390) await check(`live_mobile_nav_${i}`, `document.querySelectorAll('.navy-top-bar').length===1 && getComputedStyle(document.querySelector('.navy-desktop-links')).display==='none' && getComputedStyle(document.querySelector('.navy-mobile-toggle')).display==='grid' && getComputedStyle(document.querySelector('.stitch-bottom-links')).position==='fixed'`);
   if(width===1440) await check(`live_desktop_sidebar_${i}`, `document.querySelectorAll('.navy-top-bar').length===1 && getComputedStyle(document.querySelector('.navy-desktop-links')).flexDirection==='column' && getComputedStyle(document.querySelector('.navy-mobile-toggle')).display==='none' && document.querySelector('.navy-top-bar').getBoundingClientRect().width===240`);
   if(i===1) {
    await wait("!!document.querySelector('.fixture-bulletin .fixture-league-choice')");
    await check('phase2_three_status_tabs_'+width,"document.querySelectorAll('.navy-match-tabs button').length===3 && document.querySelector('.navy-match-tabs button:nth-child(2)').getAttribute('aria-pressed')==='true'");
    await check('phase2_single_status_control_'+width,"document.querySelector('.navy-match-center .fixture-bulletin-fields select[aria-label=\"Maç durumu filtresi\"]')===null");
    await check('phase2_verified_records_separate_'+width,"!!document.querySelector('.navy-match-record-intro') && document.querySelector('.navy-match-record-intro').getBoundingClientRect().top > document.querySelector('.navy-match-source-area').getBoundingClientRect().top");
    await evaluate("document.querySelector('.navy-match-tabs button:nth-child(1)').click()");
    await wait("document.querySelector('.fixture-bulletin-empty')?.textContent.includes('canlı durum')");
    await check('phase2_live_empty_is_truthful_'+width,"document.querySelector('.navy-match-tabs button:nth-child(1)').getAttribute('aria-pressed')==='true' && !document.querySelector('.navy-match-center .fixture-match-card')");
    await evaluate("document.querySelector('.navy-match-tabs button:nth-child(3)').click()");
    await wait("document.querySelector('.fixture-bulletin-empty')?.textContent.includes('tamamlanan maç yok')");
    await check('phase2_finished_empty_is_truthful_'+width,"document.querySelector('.navy-match-tabs button:nth-child(3)').getAttribute('aria-pressed')==='true' && !document.querySelector('.navy-match-center .fixture-match-card')");
    await evaluate("document.querySelector('.navy-match-tabs button:nth-child(2)').click()");
    await wait("!!document.querySelector('.navy-match-center .fixture-match-card')");
    await check('phase2_upcoming_restored_'+width,"document.querySelector('.navy-match-tabs button:nth-child(2)').getAttribute('aria-pressed')==='true'");

    await check('real_match_cards_default_'+width,"!!document.querySelector('.fixture-bulletin .fixture-card-grid') && document.querySelector('.fixture-bulletin button[aria-label=\"Kart görünümü\"]').getAttribute('aria-pressed')==='true'");
    await check('real_colorful_league_chip_'+width,"document.querySelector('.fixture-bulletin .fixture-tone-bundesliga')!==null");
    await check('real_league_color_'+width,"getComputedStyle(document.querySelector('.fixture-bulletin .fixture-tone-bundesliga')).getPropertyValue('--fixture-accent').trim().toLowerCase()==='#4edea3'");
    await evaluate("document.querySelector('.fixture-bulletin button[aria-label=\"Liste görünümü\"]').click()");
    await wait("!!document.querySelector('.fixture-bulletin .source-fixtures-table')");
    await check('real_list_accessible_'+width,"!!document.querySelector('.fixture-bulletin .source-fixtures-table')");
    await evaluate("document.querySelector('.fixture-bulletin button[aria-label=\"Kart görünümü\"]').click()");
    await wait("!!document.querySelector('.fixture-bulletin .fixture-match-card')");
    await check('real_card_visible_'+width,"document.querySelector('.fixture-bulletin .fixture-match-card').getBoundingClientRect().height>=150 && document.querySelector('.fixture-bulletin .fixture-match-card').getBoundingClientRect().width>=240");
   }
   if(i===2) {
    await check('phase3_prediction_premium_hero_'+width,"!!document.querySelector('.navy-p3-predictions .navy-p3-hero') && !!document.querySelector('.navy-p3-predictions .navy-p3-fact-strip')");
    await wait("!!document.querySelector('.navy-p3-predictions .stitch-prediction-card')");
    await check('phase3_prediction_evidence_not_fabricated_'+width,"document.querySelector('#temporary-predictions')?.parentElement.textContent.includes('Yayın isabeti') && document.querySelector('#temporary-predictions')?.parentElement.textContent.includes('—') && document.querySelector('.navy-p3-predictions .stitch-prediction-card').textContent.includes('Doğrulanmamış') && document.querySelector('.navy-p3-predictions .navy-p3-hero-note').textContent.includes('kanıtı doğrulanmadı')");
    await check('phase3_prediction_audit_retained_'+width,"!!document.querySelector('.navy-p3-predictions .stitch-prediction-audit') && document.querySelectorAll('.navy-p3-predictions .stitch-prediction-quick-filters button').length===3");
    await evaluate("document.querySelector('.navy-p3-predictions .stitch-prediction-quick-filters button:nth-child(2)').click()");
    await check('phase3_pending_filter_'+width,"document.querySelector('.navy-p3-predictions .stitch-prediction-quick-filters button:nth-child(2)').getAttribute('aria-pressed')==='true'");
    await evaluate("document.querySelector('.navy-p3-predictions .stitch-prediction-quick-filters button:nth-child(1)').click()");
   }
   if(i===3) {
    await wait("!!document.querySelector('[aria-label=\"R2 maç analizi\"] select option[value=\"fr.1\"]')");
    await check('phase3_r2_analysis_primary_'+width,"!!document.querySelector('[aria-label=\"R2 maç analizi\"]') && document.querySelector('[aria-label=\"R2 maç analizi\"] select option[value=\"be.1\"]')!==null && !document.querySelector('.navy-p3-analysis details').open");
    await evaluate("document.querySelector('.navy-p3-analysis details').open=true");
    await wait("!!document.querySelector('.navy-p3-analysis .stitch-analysis-team-bar')");
    await check('phase3_analysis_premium_hero_'+width,"!!document.querySelector('.navy-p3-analysis .navy-p3-hero') && document.querySelectorAll('.navy-p3-analysis .navy-p3-fact-strip>div').length===3");
    await check('phase3_analysis_sql_scope_'+width,"document.querySelector('.navy-p3-analysis .navy-p3-hero-note').textContent.includes('R2 geçmiş arşivi') && document.querySelector('.navy-p3-analysis .stitch-analysis-team-bar').textContent.includes('FC Bayern München')");
    await check('phase3_analysis_form_and_model_gate_'+width,"document.querySelector('.navy-p3-analysis #analysis-league')?.value==='de.bl1' && document.querySelector('.navy-p3-analysis #analysis-season')?.value==='2026-2027' && !document.querySelector('.stitch-view-data-analysis .stitch-analysis-technical').open");
   }
   if(i===4) {
    await wait("!!document.querySelector('.navy-p3-r2 tbody tr')");
    await check('phase3_archive_premium_hero_'+width,"!!document.querySelector('.navy-p3-archive .navy-p3-hero') && !!document.querySelector('.navy-p3-archive-content #navy-p3-r2-heading')");
    await check('phase3_archive_r2_scope_'+width,"document.querySelector('.navy-p3-r2 select[aria-label=\"Arşiv ligi\"]').value==='fr.1' && document.querySelector('.navy-p3-r2 select[aria-label=\"Arşiv sezonu\"]').value==='2025-2026' && !document.querySelector('.navy-p3-archive-content .match-center')");
    await check('phase3_archive_history_locked_'+width,"!document.querySelector('.navy-p3-archive-content').textContent.includes('Kayıt kapsamı') && document.querySelector('.navy-p3-r2').textContent.includes('R2 arşiv bütünlüğü doğrulandı')");
    await check('phase3_archive_analysis_link_'+width,"document.querySelector('.navy-p3-r2 tbody a').href.includes('league=fr.1') && document.querySelector('.navy-p3-r2 tbody a').href.includes('season=2025-2026')");
    await evaluate("(()=>{const c=document.querySelector('[aria-label=\"Arşiv skor filtresi\"]');c.value='unscored';c.dispatchEvent(new Event('change',{bubbles:true}));})()");
    await wait("document.querySelector('.navy-p3-r2 tbody')?.textContent.includes('Kaynakta skor yok') && !document.querySelector('.navy-p3-r2 tbody')?.textContent.includes('Kaynak skoru (teyitsiz)')");
    await check('phase3_archive_attribution_'+width,"document.querySelector('.navy-p3-r2').textContent.includes('OpenFootball') && document.querySelector('.navy-p3-r2').textContent.includes('CC0')");
   }
   if(i===3) {
    await check('analysis_filters_aligned_'+width,"document.querySelector('#analysis-league')?.getBoundingClientRect().top === document.querySelector('#analysis-season')?.getBoundingClientRect().top");
   }
   if(i===0) {
    await wait("document.querySelectorAll('.stitch-home-kpi').length===4");
    await check('seven_archive_links_'+width,"(()=>{const links=[...document.querySelectorAll('section[aria-labelledby=home-leagues-title] a[href*=league]')];return links.length===7 && new Set(links.map(a=>new URL(a.href).searchParams.get('league'))).size===7 && links.every(a=>new URL(a.href).searchParams.has('season'));})()");
    await check('reference_no_duplicate_navigation_'+width,"document.querySelectorAll('.navy-top-bar').length===1 && document.querySelectorAll('main').length===1");
    await check('reference_four_kpis_'+width,"document.querySelectorAll('.stitch-home-kpi').length===4 && document.querySelector('.stitch-home-kpis').getBoundingClientRect().top<document.querySelector('.stitch-home-feed').getBoundingClientRect().top");
    await check('reference_three_tabs_'+width,"document.querySelectorAll('.stitch-home-tabs [role=tab]').length===3 && document.querySelector('#stitch-home-tab-predictions').getAttribute('aria-selected')==='true' && !document.querySelector('#stitch-home-panel-predictions').hidden && document.querySelector('#stitch-home-panel-fixtures').hidden");
    await check('reference_three_summary_metrics_'+width,"document.querySelectorAll('.stitch-home-summary > div').length===3");
    await check('reference_kpi_columns_'+width,"getComputedStyle(document.querySelector('.stitch-home-kpis')).gridTemplateColumns.split(' ').length==="+(width===390?2:4));
    if(width===1440) await check('reference_desktop_full_width',"document.querySelector('.stitch-home').getBoundingClientRect().width>=900");
    await wait("!!document.querySelector('.stitch-home-prediction-card')");
    await check('reference_real_api_prediction_'+width,"document.querySelector('.stitch-home-prediction-card').textContent.includes('SENTETİK Ev Takımı') && document.querySelector('.stitch-home-prediction-card').textContent.includes('İstatistiksel analiz') && !document.querySelector('.stitch-home-prediction-card').textContent.includes('model olasılığı')");
    await evaluate("document.querySelector('#stitch-home-tab-fixtures').click()");
    await wait("!!document.querySelector('#stitch-home-panel-fixtures .fixture-match-card')");
    await check('fixture_cards_default_'+width,"document.querySelector('#stitch-home-panel-fixtures .fixture-card-grid')!==null && document.querySelector('#stitch-home-panel-fixtures .fixture-match-card').textContent.includes('SENTETİK')");
    await check('fixture_league_chips_'+width,"document.querySelectorAll('#stitch-home-panel-fixtures .fixture-league-choice').length===11 && ['fixture-tone-bundesliga','fixture-tone-premier','fixture-tone-laliga','fixture-tone-seriea','fixture-tone-ligue1','fixture-tone-belgium','fixture-tone-superlig'].every(tone=>!!document.querySelector('#stitch-home-panel-fixtures .fixture-league-choice.'+tone))");
    await evaluate("document.querySelector('#stitch-home-panel-fixtures .fixture-league-choice.fixture-tone-laliga').click()");
    await wait("!!document.querySelector('#stitch-home-panel-fixtures .fixture-match-card') && document.querySelector('#stitch-home-panel-fixtures .fixture-match-card').textContent.includes('SENTETİK Madrid')");
    await check('fixture_r2_laliga_date_only_'+width,"document.querySelector('#stitch-home-panel-fixtures .fixture-match-card').textContent.includes('Kesin saat yok') && document.querySelector('#stitch-home-panel-fixtures .fixture-match-card').textContent.includes('R2 kaynak arşivi')");
    await evaluate("document.querySelector('#stitch-home-panel-fixtures .fixture-league-choice.fixture-tone-premier').click()");
    await wait("!!document.querySelector('#stitch-home-panel-fixtures .fixture-match-card') && document.querySelector('#stitch-home-panel-fixtures .fixture-match-card').textContent.includes('SENTETİK London')");
    await check('fixture_future_premier_window_'+width,"document.querySelector('#stitch-home-panel-fixtures .fixture-match-card').textContent.includes('Kesin saat yok') && document.querySelector('#stitch-home-panel-fixtures .fixture-match-card').textContent.includes('SENTETİK London')");
    await evaluate("document.querySelector('#stitch-home-panel-fixtures .fixture-league-choice.fixture-tone-all').click()");
    await evaluate("document.querySelector('#stitch-home-panel-fixtures button[aria-label=\"Liste görünümü\"]').click()");
    await wait("!!document.querySelector('#stitch-home-panel-fixtures .source-fixtures-table tbody tr')");
    await check('fixture_list_toggle_'+width,"document.querySelector('#stitch-home-panel-fixtures button[aria-label=\"Liste görünümü\"]').getAttribute('aria-pressed')==='true'");
    await evaluate("document.querySelector('#stitch-home-panel-fixtures button[aria-label=\"Kart görünümü\"]').click()");
    await wait("!!document.querySelector('#stitch-home-panel-fixtures .fixture-match-card')");

    await check('reference_fixture_tab_'+width,"document.querySelector('#stitch-home-tab-fixtures').getAttribute('aria-selected')==='true'");
    await evaluate("document.querySelector('#stitch-home-tab-results').click()");
    await check('reference_results_no_fabrication_'+width,"document.querySelector('#stitch-home-panel-results').textContent.toLocaleLowerCase('tr-TR').includes('doğrulanmış') && document.querySelector('#stitch-home-panel-predictions').hidden");
    await evaluate("document.querySelector('#stitch-home-tab-predictions').click()");
    await check('reference_prediction_tab_restored_'+width,"!document.querySelector('#stitch-home-panel-predictions').hidden");
   }
   if(i===1) await sleep(450);
   await shot(`stitch-live-${width}-${i}.png`,true);
  }
 }


 // Dedicated widths for the actual Match Center beyond the primary 390/1440 sweep.
 for (const width of [360,768,1280]) {
  await call('Emulation.setDeviceMetricsOverride',{width,height:900,deviceScaleFactor:1,mobile:width<700});
  await call('Emulation.setTouchEmulationEnabled',{enabled:width<700});
  await call('Page.navigate',{url:new URL('/matches',base).href});
  await wait("!!document.querySelector('.navy-match-tabs') && !!document.querySelector('.navy-match-hero')");
  await wait("!!document.querySelector('.navy-match-center .fixture-match-card')");
  await check('phase2_extra_width_no_overflow_'+width,"document.documentElement.scrollWidth<=innerWidth");
  await check('phase2_extra_width_tabs_'+width,"document.querySelectorAll('.navy-match-tabs button').length===3");
  await check('phase2_extra_width_cards_'+width,"document.querySelector('.navy-match-center .fixture-match-card').getBoundingClientRect().width>=230");
  await shot('navy-match-center-'+width+'.png',true);
 }


 // Extra Phase 3 responsive acceptance: three real data pages at narrow/tablet/wide widths.
 for(const width of [360,768,1280]) {
  await call('Emulation.setDeviceMetricsOverride',{width,height:900,deviceScaleFactor:1,mobile:width<700});
  await call('Emulation.setTouchEmulationEnabled',{enabled:width<700});
  for(const [page,label,selector] of [
    ['/predictions','predictions','.navy-p3-predictions .navy-p3-hero'],
    ['/analysis','analysis','[aria-label="R2 maç analizi"]'],
    ['/archive','archive','.navy-p3-archive .navy-p3-hero']
  ]) {
    await call('Page.navigate',{url:new URL(page,base).href});
    await wait("document.readyState==='complete' && !!document.querySelector('.navy-phase3-page')");
    await wait("!!document.querySelector('"+selector+"')");
    await check('phase3_responsive_no_overflow_'+width+'_'+label,"document.documentElement.scrollWidth<=innerWidth");
    const content = label === 'analysis'
      ? "document.querySelector('[aria-label=\"R2 maç analizi\"] form').getBoundingClientRect().width>0"
      : "document.querySelectorAll('.navy-p3-fact-strip>div').length===" + (label === 'archive' ? 2 : 3);
    await check('phase3_responsive_sections_'+width+'_'+label,content+" && document.querySelectorAll('.navy-site-footer').length===1");
    await shot('navy-phase3-'+width+'-'+label+'.png',true);
  }
 }

 for (const width of [390,1440]) {
  await call('Emulation.setDeviceMetricsOverride',{width,height:900,deviceScaleFactor:1,mobile:width<700});
  await call('Emulation.setTouchEmulationEnabled',{enabled:width<700});
  const path=new URL('/analysis?view=advanced',base);
  path.searchParams.set('home','SENTETİK Ev Takımı');
  path.searchParams.set('away','SENTETİK Konuk Takımı');
  await call('Page.navigate',{url:path.href});
  const section="document.querySelector('#analysis-v2-heading')?.closest('section')";
  const submit=`${section}?.querySelector('button[type=submit]')`;
  await wait(`!!${submit} && !${submit}.disabled`);
  await evaluate(`${submit}.click()`);
  await wait(`${section}.textContent.includes('Net avantaj yok')`);
  await check('v2_no_overflow_'+width,"document.documentElement.scrollWidth <= innerWidth");
  const contents=['Net avantaj yok','Son 20 maç','2.5 Üst','Toplam gol / maç','İstatistiksel değerlendirme puanı'];
  for (const [index, content] of contents.entries()) {
   await evaluate(`${section}.querySelectorAll('nav button')[${index}].click()`);
   await wait(`${section}.textContent.includes(${JSON.stringify(content)})`);
   await check('v2_section_'+index+'_'+width,`${section}.querySelectorAll('nav button')[${index}].getAttribute('aria-pressed')==='true'`);
  }
  await evaluate(`${section}.querySelectorAll('nav button')[1].click()`);
  await wait(`${section}.querySelector('[data-form-window="5"]')?.dataset.complete==='true'`);
  await check('v2_incomplete_windows_hide_statistics_'+width,
   `[10,20].every(size=>Array.from(${section}.querySelectorAll('[data-form-window="'+size+'"]')).every(card=>card.dataset.complete==='false' && !card.querySelector('dl') && card.textContent.includes('yalnızca 5')))`);
  await shot('analysis-advanced-'+width+'.png',true);
  path.searchParams.set('day','2025-05-01');
  await call('Page.navigate',{url:path.href});
  await wait(`!!${submit} && !${submit}.disabled && !!${section}.querySelector('input[type=date]')`);
  await evaluate(`${submit}.click()`);
  await wait(`${section}.textContent.includes('erişilebilir olduğu kanıtlanamadı')`);
  await check('v2_historical_abstains_'+width,`!${section}.textContent.includes('İstatistiksel değerlendirme puanı')`);
  await call('Page.navigate',{url:new URL('/matches',base).href});
  const dailyLink="document.querySelector('[aria-label=\"Yedi lig günlük R2 fikstürü\"] a[href*=\"match_id=synthetic-daily-v3\"]')";
  await wait(`!!${dailyLink}`);
  await check('daily_seven_league_filters_'+width,"document.querySelectorAll('[aria-label=\"R2 günlük lig seçimi\"] button').length===8");
  await check('v3_daily_fixture_link_'+width,`${dailyLink}.textContent==='Analiz Et' && new URL(${dailyLink}.href).searchParams.get('season')==='2026-2027'`);
  const predictionPath=new URL('/predictions',base);
  predictionPath.search=new URL(await evaluate(`${dailyLink}.href`)).search;
  await evaluate(`${dailyLink}.click()`);
  await wait(`!!${section} && ${section}.textContent.includes('Net avantaj yok')`);
  await check('v3_automatic_daily_comparison_'+width,`${section}.textContent.includes('Kesin başlama saati arşivde yok')`);
  await check('daily_analysis_excludes_prediction_link_'+width,`!${section}.querySelector('a[href^="/predictions?"]')`);
  await call('Page.navigate',{url:predictionPath.href});
  await wait("!!document.querySelector('#prediction-v3-title') && document.querySelector('main').textContent.includes('Maç öncesi zaman kanıtı yetersiz')");
  await check('v3_prediction_no_overflow_'+width,"document.documentElement.scrollWidth<=innerWidth");
  await check('v3_no_false_history_'+width,"document.querySelector('main').textContent.includes('Doğrulanmış V3 maç öncesi yayın kaydı bulunmuyor')");
  await call('Page.navigate',{url:new URL('/matches/'+uid+'?source=history',base).href});
  await wait("document.querySelector('#match-team-analysis-heading') && document.querySelectorAll('[data-team-analysis]').length===2");
  const fourWindows="Array.from(document.querySelectorAll('[data-form-window]'))";
  await check('match_analysis_four_matches_'+width,`${fourWindows}.length===6 && ${fourWindows}.every(card=>card.dataset.complete==='false' && !card.querySelector('dl') && card.textContent.includes('Kullanılan örnek: 4') && card.textContent.includes('2026-08-22 – 2026-09-19'))`);
  await check('match_analysis_real_zero_and_missing_cards_'+width,"document.querySelector('[data-team-analysis]').textContent.includes('0 · 2 maç') && document.querySelector('[data-team-analysis]').textContent.includes('Kırmızı kart ortalamasıVeri yok') && Array.from(document.querySelectorAll('[data-team-analysis]'))[1].textContent.includes('Henüz kart verisi yok')");
  await check('match_analysis_dark_no_overflow_'+width,"getComputedStyle(document.querySelector('[data-team-analysis]')).backgroundColor==='rgb(24, 28, 33)' && document.documentElement.scrollWidth<=innerWidth");
  await shot('analysis-match-detail-'+width+'.png',true);

  const comparePath=new URL('/analysis',base);
  comparePath.searchParams.set('home','SENTETİK Ev Takımı');
  comparePath.searchParams.set('away','SENTETİK Konuk Takımı');
  await call('Page.navigate',{url:comparePath.href});
  const compareForm="document.querySelector('[aria-label=\"R2 maç analizi\"] button[type=submit]')";
  await wait(`!!${compareForm} && !${compareForm}.disabled`);
  await evaluate(`${compareForm}.click()`);
  await wait("document.querySelectorAll('[data-team-analysis]').length===2");
  await check('r2_analysis_four_matches_'+width,`${fourWindows}.length===6 && ${fourWindows}.every(card=>card.dataset.complete==='false' && !card.querySelector('dl')) && document.documentElement.scrollWidth<=innerWidth`);
  await shot('analysis-comparison-'+width+'.png',true);

 }
 assert.equal(errors.length,0,errors.join(','));
 console.log(`STITCH_BROWSER_PASS ${checks.length} checks; 42 screenshots including six analysis screens`);
} finally { if(socket) socket.close(); child.kill(); await rm(profile,{recursive:true,force:true,maxRetries:5,retryDelay:200}).catch(()=>{}); }
