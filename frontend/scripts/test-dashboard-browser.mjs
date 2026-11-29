// Local production UI only. All API responses are intercepted test fixtures.
// This runner cannot open a production origin or reach a real backend/R2.
import { spawn } from 'node:child_process';
import { mkdtemp, readFile, writeFile, mkdir, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { resolve, join, basename } from 'node:path';
import assert from 'node:assert/strict';
const base = new URL(process.argv[2] || 'http://127.0.0.1:3106');
if (base.protocol !== 'http:' || !['127.0.0.1','localhost'].includes(base.hostname) || base.username || base.password || base.pathname !== '/' || base.search || base.hash) throw Error('LOCAL_ORIGIN_REQUIRED');
const output = resolve(process.argv[3] || 'reports/stitch-dark-3d');
const chrome = process.env.CHROME_PATH || 'C:/Program Files/Google/Chrome/Application/chrome.exe';
const profile = await mkdtemp(join(tmpdir(),'ma-premium-'));
await mkdir(output,{recursive:true});
const child = spawn(chrome,['--headless=new','--no-first-run','--no-default-browser-check','--remote-debugging-port=0',`--user-data-dir=${profile}`,'about:blank'],{windowsHide:true,stdio:'ignore'});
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
 for(let n=0;n<100;n++){try{port=Number((await readFile(join(profile,'DevToolsActivePort'),'utf8')).split('\n')[0]);break;}catch{await sleep(100);}}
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
  if(message.method==='Fetch.requestPaused') void intercept(message.params).catch(()=>errors.push('INTERCEPTION_FAILED'));
 });
 async function intercept({requestId,request}) {
  const url=new URL(request.url);
  if(url.origin!==base.origin || request.method!=='GET') {
   errors.push('BLOCKED_NONLOCAL_OR_NON_GET'); await call('Fetch.failRequest',{requestId,errorReason:'BlockedByClient'});return;
  }
  if(url.pathname.startsWith('/api/')) {
   apiReads++;
   const isMatches=url.pathname==='/api/v1/matches';
   let rows=mode==='fixture' && isMatches ? matches : [];
   if(url.pathname==='/api/v1/source-bulletin')rows={matches:mode==='fixture'?matches.map((m,i)=>({...m,provider_match_id:'test-'+i,league_id:'de.bl1',source:'OpenLigaDB',score:i===0?[0,0]:null})):[],failures:[],available_leagues:['de.bl1'],window_start:day,window_end:day,last_observed_at:day+'T12:00:00Z',live_guaranteed:false};
   if(url.pathname==='/api/v1/performance'&&mode==='fixture')rows=[{date:day,wins:2,losses:1,predictions:3,analyzed_matches:2,hit_rate:2/3}];
   await call('Fetch.fulfillRequest',{requestId,responseCode:mode==='error'?503:200,responseHeaders:[{name:'content-type',value:'application/json'},{name:'cache-control',value:'no-store'}],body:Buffer.from(JSON.stringify(mode==='error'?{detail:'TEST_UNAVAILABLE'}:rows)).toString('base64')});return;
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
 const size=async(width,mobile=false)=>{
  await call('Emulation.setDeviceMetricsOverride',{width,height:mobile?844:1100,deviceScaleFactor:1,mobile});
  await call('Emulation.setTouchEmulationEnabled',{enabled:mobile});await sleep(150);
 };
 const navigate=async path=>{
  await call('Page.navigate',{url:new URL(path,base).href});
  await wait(`document.readyState==='complete' && !!document.querySelector('.premium-dashboard') && document.fonts.status==='loaded'`);
  await wait(`!document.querySelector('.center-loading')`);await sleep(600);
 };
 const key=async(key,code,num)=>{await call('Input.dispatchKeyEvent',{type:'keyDown',key,code,windowsVirtualKeyCode:num});await call('Input.dispatchKeyEvent',{type:'keyUp',key,code,windowsVirtualKeyCode:num});};
 await call('Page.enable');await call('Runtime.enable');await call('Network.enable');
 await call('Fetch.enable',{patterns:[{urlPattern:'*'}]});
 await call('Emulation.setEmulatedMedia',{features:[{name:'prefers-reduced-motion',value:'no-preference'}]});
 await size(1440);await navigate('/');
 await check('stitch_dark_home_and_mint_active_nav',`getComputedStyle(document.body).backgroundColor==='rgb(10, 14, 19)' && getComputedStyle(document.querySelector('.nav-link.active')).color==='rgb(78, 222, 163)'`);
 await check('empty_has_no_fabricated_match_or_rate',`document.body.innerText.includes('Seçilen filtrelerde maç bulunamadı') && document.body.innerText.includes('Doğrulanmış sonuç bekleniyor') && document.querySelectorAll('.football-kpi-value')[2].textContent==='—' && !document.querySelector('.trend-chart')`);
 await check('macanalizi_brand_logo_and_single_main',`document.querySelector('.brand strong').textContent==='macanalizi' && document.querySelector('.brand img').naturalWidth>0 && document.querySelectorAll('main').length===1`);
 for(const width of [1440,1280,390,360]) {
  await size(width,width<700);
  await check(`no_overflow_${width}`,`document.documentElement.scrollWidth<=innerWidth && [...document.querySelectorAll('.football-kpi,.insight-card')].every(e=>{const r=e.getBoundingClientRect();return r.left>=0&&r.right<=innerWidth})`);
  await shot(`overview-${width}-empty.png`,true);
 }
 await evaluate(`document.querySelector('.mobile-menu-toggle').focus()`);await key(' ','Space',32);
 await wait(`document.querySelector('.mobile-menu-toggle').getAttribute('aria-expanded')==='true'`);
 await check('mobile_menu_six_readable_links',`document.documentElement.scrollWidth<=innerWidth && [...document.querySelectorAll('.nav-link')].filter(e=>e.getClientRects().length&&e.getBoundingClientRect().height>=44).length===6`);
 await shot('mobile-menu.png');await key('Escape','Escape',27);
 await check('escape_returns_visible_focus',`document.querySelector('.mobile-menu-toggle').getAttribute('aria-expanded')==='false' && document.activeElement===document.querySelector('.mobile-menu-toggle') && document.activeElement.matches(':focus-visible')`);
 mode='error';await navigate('/');
 await check('api_failure_no_fake_content',`document.body.innerText.includes('Veri kaynağına bağlanılamadı') && document.body.innerText.includes('Tahmin verisine ulaşılamadı') && !document.querySelector('.trend-chart')`);
 mode='fixture';await navigate('/');
 await evaluate(`const label=document.createElement('div');label.textContent='SENTETİK UI TESTİ · GERÇEK MAÇ VERİSİ DEĞİL';label.style.cssText='position:fixed;top:0;right:0;z-index:99;font:10px sans-serif;background:#003824;color:#4EDEA3;padding:4px;pointer-events:none';document.body.append(label)`);
 await wait(`document.querySelectorAll('.source-fixtures-table tbody tr').length===1 && !!document.querySelector('.trend-chart')`);
 await check('chart_from_api_results_only',`document.querySelectorAll('.trend-day').length===1 && document.querySelector('.trend-day').getAttribute('aria-label').includes('2 başarılı, 1 başarısız')`);
 const select=async(label,value)=>evaluate(`(()=>{const e=document.querySelector('[aria-label="${label}"]');e.value='${value}';e.dispatchEvent(new Event('change',{bubbles:true}))})()`);
 await select('Maç durumu filtresi','all');await wait(`document.querySelectorAll('.source-fixtures-table tbody tr').length===2`);
 await check('zero_score_and_missing_score',`document.querySelector('.source-fixtures-table').innerText.includes('0 – 0') && document.querySelector('.source-fixtures-table').innerText.includes('—')`);
 await select('Kaynak lig filtresi','uefa.cl');await wait(`!document.querySelector('.source-fixtures-table')`);
 await select('Kaynak lig filtresi','de.bl1');await wait(`document.querySelectorAll('.source-fixtures-table tbody tr').length===2`);
 await select('Maç durumu filtresi','finished');await wait(`document.querySelectorAll('.source-fixtures-table tbody tr').length===1`);
 await check('status_filter',`document.querySelector('tbody').textContent.includes('Test Ev Takımı')`);
 await select('Maç durumu filtresi','all');
 await evaluate(`document.querySelector('input[placeholder="Takım adı"]').focus()`);await call('Input.insertText',{text:'Uzun'});
 await wait(`document.querySelectorAll('.source-fixtures-table tbody tr').length===1`);
 await check('team_search',`document.querySelector('tbody').textContent.includes('Uzun İsimli')`);
 await evaluate(`Array.from(document.querySelectorAll('button')).find(e=>e.textContent==='Filtreleri sıfırla').click()`);
 await wait(`document.querySelectorAll('.source-fixtures-table tbody tr').length===1`);
 await select('Maç durumu filtresi','all');
 for(const width of [1440,1280,390,360]) {
  await size(width,width<700);await evaluate(`window.scrollTo(0,0)`);await sleep(250);
  await check(`fixture_no_overflow_${width}`,`document.documentElement.scrollWidth<=innerWidth`);
  await shot(`overview-${width}-fixture.png`,true);
 }
 await size(1440);await evaluate(`window.scrollTo(0,0)`);
 const position=await evaluate(`(()=>{const r=document.querySelector('.football-kpi').getBoundingClientRect();return {x:r.left+r.width*.8,y:r.top+r.height*.3}})()`);
 await call('Input.dispatchMouseEvent',{type:'mouseMoved',...position});await sleep(450);
 await check('desktop_tilt',`!!document.querySelector('.football-kpi[data-tilt-active]')`);
 await call('Emulation.setEmulatedMedia',{features:[{name:'prefers-reduced-motion',value:'reduce'}]});await sleep(200);
 await check('reduced_motion',`!document.querySelector('[data-tilt-active]') && document.getAnimations().filter(a=>a.playState==='running').length===0`);
 await call('Emulation.setEmulatedMedia',{features:[{name:'prefers-reduced-motion',value:'no-preference'}]});await size(390,true);
 await call('Input.dispatchMouseEvent',{type:'mouseMoved',x:100,y:400});await sleep(300);
 await check('touch_no_tilt',`!document.querySelector('[data-tilt-active]')`);
 await size(1440);await evaluate(`document.querySelector('.nav-link[href="/matches"]').click()`);
 await wait(`location.pathname==='/matches' && !document.querySelector('.premium-dashboard')`);
 await check('shared_theme_after_navigation',`getComputedStyle(document.body).backgroundColor==='rgb(10, 14, 19)'`);
 assert.deepEqual(errors,[]); checks.push('no_unhandled_or_external_requests');
 const report={evidence:'LOCAL_PRODUCTION_BUILD_EMPTY_AND_SYNTHETIC_FIXTURES',checks,passed:checks.length,api_fixture_reads:apiReads,production_requests:0,SQL_WRITE:'NOT_RUN',R2_WRITE:'NOT_RUN',LIVE_DELETE:'NOT_RUN',SAFE_TO_DELETE:'NO',AUTO_RETENTION_DELETE_ENABLED:false,OPERATIONAL_DELETE_ENABLED:false};
 await writeFile(join(output,'browser-report.json'),JSON.stringify(report,null,2)+'\n');console.log(JSON.stringify(report,null,2));
} finally {
 socket?.close();child.kill();await sleep(1000);
 const target=resolve(profile),root=resolve(tmpdir());
 if(target.startsWith(root+'\\') || target.startsWith(root+'/')) {
  if(basename(target).startsWith('ma-premium-')) await rm(target,{recursive:true,force:true,maxRetries:3,retryDelay:200}).catch(()=>{});
 }
}
