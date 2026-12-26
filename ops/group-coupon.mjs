// The workflow checks out the deployed coupon engine at a pinned revision.
import {registerHooks} from 'node:module'
import {pathToFileURL} from 'node:url'
import {realpathSync,writeFileSync} from 'node:fs'
import assert from 'node:assert/strict'
import {setTimeout as wait} from 'node:timers/promises'

const repo='donozoyout-ux/Ma-analiz'
const branch='codex/telegram-delivery-receipts'
const host='https://ma-analiz-2.onrender.com'
const zone={timeZone:'Europe/Istanbul'}
const date=t=>new Date(t).toLocaleDateString('sv-SE',zone)
const clock=t=>new Date(t).toLocaleTimeString('tr-TR',{...zone,hour:'2-digit',minute:'2-digit'})
const day=date(Date.now())
const fmt=n=>n.toLocaleString('tr-TR',{minimumFractionDigits:2,maximumFractionDigits:4})
const lib=pathToFileURL(realpathSync('engine/frontend/src/lib')+'/').href
registerHooks({resolve(name,ctx,next){
  if(ctx.parentURL?.startsWith(lib)&&['./odds-list','./paper-coupon'].includes(name))return next(name+'.ts',ctx)
  return next(name,ctx)
}})
const {marketOffers,pricedRows,combine}=await import(lib+'virtual-wallet.ts')
const {markets}=await import(lib+'paper-coupon.ts')

// V10.9 (issue #201 feedback loop): rank legs by calibrated probability. The pinned
// engine (ce22555f) stays frozen; calibration lives here. Validated out-of-sample on
// 2026-27 (fit 2024-26): coupon win rate 35.2% -> 42.9% on the shipped 3->4 spec;
// the engine's raw 1X2 probabilities understate home sides and overstate away sides
// (~6pp each). League filter and probability gate were rejected on evidence
// (reports/V10.9_STRATEGIES_2026-12-26.md). Regenerate CAL after every backtest run:
//   cd backend && python scripts/v109_strategies.py --emit-calibration
// V10.9 feedback loop: calibrated leg probabilities fitted offline from the verified
// archive backtest (pin ad38d742fc3a898a280a3f472f65e35d0fe2bab48cbefc7d442abffd46ead242) via backend/scripts/v109_strategies.py --emit-calibration
// (6401 matches). The engine's raw 1X2 probabilities understate home sides and overstate
// away sides (validated out-of-sample on 2026-27); goal markets calibrate within ~1.3pp.
// bucket = floor(p/0.05) clamped to 0..19; missing bucket -> prior; shrinkage k=20.
// Regenerate after every backtest run; keep this table and the experiment report in sync.
const CAL={"1X2:0":{"b":{"0":0.4179,"1":0.3657,"10":0.6117,"11":0.6395,"12":0.6962,"13":0.7254,"14":0.5651,"15":0.4907,"16":0.4656,"2":0.2153,"3":0.2127,"4":0.2189,"5":0.3058,"6":0.3591,"7":0.4343,"8":0.497,"9":0.5446},"prior":0.4388},"1X2:1":{"b":{"2":0.2146,"3":0.1798,"4":0.2388,"5":0.2721,"6":0.2744,"7":0.2277,"8":0.2385},"prior":0.2504},"1X2:2":{"b":{"1":0.239,"10":0.4846,"11":0.6321,"12":0.5616,"13":0.5841,"14":0.4256,"15":0.4256,"17":0.3436,"2":0.1181,"3":0.1348,"4":0.1399,"5":0.2142,"6":0.2416,"7":0.2978,"8":0.378,"9":0.4331},"prior":0.3107},"BTTS:0":{"b":{"10":0.464,"11":0.5092,"12":0.4505,"13":0.5112,"14":0.4766,"15":0.4766,"18":0.4267,"3":0.4267,"4":0.3161,"5":0.353,"6":0.4265,"7":0.4171,"8":0.4434,"9":0.4665},"prior":0.4481},"BTTS:1":{"b":{"1":0.5733,"10":0.5341,"11":0.5566,"12":0.5829,"13":0.5735,"14":0.647,"15":0.6839,"16":0.5733,"4":0.5234,"5":0.5234,"6":0.4888,"7":0.5495,"8":0.4908,"9":0.5351},"prior":0.5519},"OVER_1_5:0":{"b":{"0":0.2022,"1":0.1417,"10":0.2804,"12":0.2022,"2":0.176,"3":0.1944,"4":0.2274,"5":0.2348,"6":0.2643,"7":0.2838,"8":0.2006,"9":0.2414},"prior":0.2225},"OVER_1_5:1":{"b":{"10":0.7586,"11":0.7994,"12":0.7162,"13":0.7357,"14":0.7655,"15":0.7724,"16":0.8055,"17":0.8243,"18":0.8583,"19":0.7978,"7":0.7978,"9":0.7196},"prior":0.7775},"OVER_2_5:0":{"b":{"10":0.4826,"11":0.4935,"12":0.5609,"13":0.5824,"14":0.5026,"15":0.5253,"17":0.4606,"2":0.4606,"3":0.3711,"4":0.2949,"5":0.3438,"6":0.3823,"7":0.4237,"8":0.4291,"9":0.4687},"prior":0.4566},"OVER_2_5:1":{"b":{"10":0.5305,"11":0.5709,"12":0.5763,"13":0.6177,"14":0.6562,"15":0.7051,"16":0.6289,"17":0.5394,"2":0.5394,"4":0.4747,"5":0.4974,"6":0.4176,"7":0.4391,"8":0.5059,"9":0.5188},"prior":0.5434},"OVER_3_5:0":{"b":{"10":0.6159,"11":0.5957,"12":0.6426,"13":0.6784,"14":0.7096,"15":0.7272,"16":0.7765,"17":0.7826,"18":0.7633,"19":0.6641,"5":0.6641,"7":0.6246,"8":0.5384,"9":0.5399},"prior":0.6805},"OVER_3_5:1":{"b":{"0":0.3359,"1":0.2367,"10":0.4601,"11":0.4616,"12":0.3754,"14":0.3359,"2":0.2174,"3":0.2248,"4":0.2726,"5":0.2897,"6":0.3221,"7":0.3574,"8":0.4039,"9":0.3849},"prior":0.3195}};
const calibrate=(market,index,p)=>{const e=CAL[market+':'+index];if(!e)return p
  const b=e.b[Math.min(Math.max(Math.floor(p/0.05),0),19)];return b==null?e.prior:b}
function select(fixtures,models,now){
  const offers=marketOffers(fixtures,models,now).filter(o=>o.observed &&
    o.fixture.date===day && date(o.observed.kickoff)===day && o.observed.kickoff>now+15*60000)
  const engineProb=new Map(offers.map(o=>[[o.fixture.id,o.market,o.index].join('|'),o.model.probability]))
  const calibrated=offers.map(o=>({...o,model:{...o.model,probability:calibrate(o.market,o.index,o.model.probability)}}))
  const groups=pricedRows(calibrated,now)
  // Spec (2026-12-21): 3–4 matches, total odds 3–4, the most probable ones.
  // V10.9: "most probable" ranks by calibrated probability; the slip keeps the
  // engine's own probabilities for honest source attribution.
  const three=combine(groups,3,3.5,true)
  const picked=three.length?three:combine(groups,4,3.5,true)
  return picked.map(p=>{const raw=engineProb.get([p.id,p.market,p.index].join('|'))
    return raw==null?p:{...p,model:{...p.model,probability:raw}}})
}
const clean=s=>s.replace(/[\p{Cc}\p{Cf}\p{Zl}\p{Zp}]/gu,' ').slice(0,80)
function message(picks){
  const total=picks.reduce((a,p)=>a*p.odds,1)
  assert.ok(picks.length>=3&&picks.length<=4&&total>=3&&total<=4)
  return ['⚽ Maç Analisti · Günün sanal kuponu',day+' · TSİ','',
    ...picks.map(p=>clock(p.kickoff)+'  '+clean(p.home)+' – '+clean(p.away)+'\n'+
      markets[p.market].label+' · '+markets[p.market].options[p.index]+'  |  '+fmt(p.odds)+
      '  |  Model %'+(100*p.model.probability).toLocaleString('tr-TR',{maximumFractionDigits:1})+'\n'),
    'Toplam oran '+fmt(total),'Bzzoiro · Oranlar değişebilir. Simülasyon sonucu garanti etmez.',
    host+'/kupon-simulasyonu'].join('\n')
}

async function read(path){
  const name=path.split('?')[0]
  for(let i=0;i<12;i++){
    const r=await fetch(host+'/api/v1/'+path,{redirect:'error',signal:AbortSignal.timeout(45000)}).catch(()=>null)
    if(!r || r.status>=500){
      console.log(name,'retry',i+1,r?.status??'timeout')
      if(i>=4)throw Error()
      await wait(8000)
      continue
    }
    if(r.ok){
      const body=await r.json()
      if(!['LOADING','EXPANDING'].includes(body.state)&&body.odds_refresh!=='LOADING')return body
      if(i===11&&Array.isArray(body.matches))return body
    }else if(r.status!==429)throw Error()
    await wait(Math.min(60,Math.max(5,Number(r.headers.get('retry-after'))||5))*1000)
  }
  throw Error()
}

async function run(request){
  const {TELEGRAM_CHAT_ID:chat,TELEGRAM_BOT_TOKEN:token,GITHUB_TOKEN:gh}=process.env
  if(!/^-[1-9]\d{0,18}$/.test(chat)||!/^\d+:[\w-]+$/.test(token)||!gh)throw Error()
  const headers={Authorization:'Bearer '+gh,'Content-Type':'application/json'}
  const root='https://api.github.com/repos/'+repo+'/contents/telegram-receipts/'+day+'/daily-coupon.'
  const claim=root+'claim.json'
  const existing=await request(claim+'?ref='+encodeURIComponent(branch),{headers})
  if(existing.status===200)return 'ALREADY_CLAIMED'
  if(existing.status!==404)throw Error()
  async function record(url,status){
    const content=Buffer.from(JSON.stringify({day,status,kind:'daily-coupon'})).toString('base64')
    const r=await request(url,{method:'PUT',headers,body:JSON.stringify({branch,message:'Daily coupon '+day+' '+status,content})})
    if(r.status!==201)throw Error()
  }
  async function telegram(method,params={}){
    const r=await request('https://api.telegram.org/bot'+token+'/'+method,{method:'POST',
      headers:{'Content-Type':'application/json'},body:JSON.stringify({chat_id:chat,...params})})
    const data=await r.json()
    if(!r.ok||data.ok!==true)throw Error()
    return data.result
  }
  // Warm the shared fixture cache before requesting the model batch.
  const feed=await read('fixtures/daily?day='+day+'&odds=true')
  const models=await read('coupon-models?day='+day)
  console.log('Bulletin',feed.matches?.length,'models',models.items?.length,models.state)
  if(models.state!=='READY'||!Array.isArray(feed.matches)||!Array.isArray(models.items))throw Error()
  const picks=select(feed.matches,models.items,Date.now())
  if(!picks.length)return 'NO_ELIGIBLE_COUPON'
  const text=message(picks)
  const group=await telegram('getChat')
  if(!['group','supergroup'].includes(group.type)||String(group.id)!==chat||date(Date.now())!==day)throw Error()
  await record(claim,'CLAIMED')
  const locked=new Date().toISOString()
  try{
    const result=await telegram('sendMessage',{text,protect_content:true,link_preview_options:{is_disabled:true}})
    if(!result.message_id||String(result.chat.id)!==chat)throw Error()
  }catch{
    await record(root+'receipt.json','UNCERTAIN')
    throw Error()
  }
  // Only the confirmed slip leaves this process. Keep identifiers and tokens out.
  if(process.argv[2]==='--send' && process.env.V107_SLIP)
    writeFileSync(process.env.V107_SLIP,JSON.stringify({day,locked,picks}),{flag:'wx',mode:0o600})
  await record(root+'receipt.json','SENT')
  return 'SENT'
}

if(process.argv[2]==='--test'){
  const now=Date.parse(day+'T08:00:00+03:00')
  const time=new Date(now-60000).toISOString(),kickoff=new Date(now+3600000).toISOString()
  const obs={provider_last_polled_at:time,observed_at:time,odds:{over_15_goals:1.5}}
  const fixtures=['a','b','c'].map(id=>({id,date:day,status:'SCHEDULED',league_id:'en.pl',home_team:id,away_team:'away'+id,
    kickoff_time:kickoff,odds_summary:{first:obs,latest:obs,observations:1,distinct_polls:1}}))
  const models=fixtures.map(f=>({id:f.id,home:f.home_team,away:f.away_team,league:f.league_id,kickoff,
    sample:[10,10],latest:['2025-01-01','2025-01-02'],simulation:{trials:10000,outcomes:[5000,3000,2000],btts:6000,over25:5000,over15:8000}}))
  const original=Date.now
  Date.now=()=>now
  const picks=select(fixtures,models,now)
  assert.equal(picks.length,3)
  assert.match(message(picks),/3,375/)
  assert.equal(select(fixtures,models,now+3600000).length,0)
  assert.equal(select(fixtures,[],now).length,0)
  assert.equal(select(fixtures.slice(0,2),models,now).length,0)
  // V10.9: the slip keeps engine probabilities; calibration only ranks selection.
  assert.match(message(picks),/Model %80\n/)
  assert.doesNotMatch(message(picks),/Model %80,/)
  // Calibrated table direction contract (fitted from the verified archive backtest).
  assert.ok(calibrate('1X2',0,0.39)>0.39,'home legs are upgraded')
  assert.ok(calibrate('1X2',2,0.37)<0.37,'away legs are downgraded')
  assert.equal(calibrate('HOME_MARGIN',0,0.5),0.5,'uncalibrated markets pass through')
  assert.ok(Number.isFinite(calibrate('1X2',0,1)),'bucket clamp never throws')
  // 4-leg fallback when no 3-leg coupon fits the window (1.4^3=2.74<3, 1.4^4=3.84).
  const obs4={provider_last_polled_at:time,observed_at:time,odds:{over_15_goals:1.4}}
  const four=['a','b','c','d'].map(id=>({id,date:day,status:'SCHEDULED',league_id:'en.pl',home_team:id,away_team:'away'+id,
    kickoff_time:kickoff,odds_summary:{first:obs4,latest:obs4,observations:1,distinct_polls:1}}))
  const models4=four.map(f=>({id:f.id,home:f.home_team,away:f.away_team,league:f.league_id,kickoff,
    sample:[10,10],latest:['2025-01-01','2025-01-02'],simulation:{trials:10000,outcomes:[5000,3000,2000],btts:6000,over25:5000,over15:8000}}))
  const picks4=select(four,models4,now)
  assert.equal(picks4.length,4)
  assert.match(message(picks4),/3,8416/)
  // Offline delivery contract. Never use real credentials or network in tests.
  Object.assign(process.env,{TELEGRAM_CHAT_ID:'-123',TELEGRAM_BOT_TOKEN:'123:fake',GITHUB_TOKEN:'test'})
  let first=true
  globalThis.fetch=async url=>{
    if(first){first=false;return new Response(null,{status:500})}
    return Response.json(url.includes('coupon-models')?{state:'READY',items:models}:{matches:fixtures})
  }
  const records=new Set()
  let sent=0
  async function mock(url,init){
    if(url.endsWith('/getChat'))return Response.json({ok:true,result:{type:'supergroup',id:-123}})
    if(url.endsWith('/sendMessage')){
      assert.equal(JSON.parse(init.body).chat_id,'-123')
      sent++
      return Response.json({ok:true,result:{message_id:1,chat:{id:-123}}})
    }
    if(init.method==='PUT'){
      assert.ok(!records.has(url))
      records.add(url)
      return new Response(null,{status:201})
    }
    return new Response(null,{status:records.has(url.split('?')[0])?200:404})
  }
  assert.equal(await run(mock),'SENT')
  assert.equal(await run(mock),'ALREADY_CLAIMED')
  assert.equal(sent,1)
  assert.equal(records.size,2)
  Date.now=original
  console.log('OFFLINE_TESTS_OK')
}else if(process.argv[2]==='--send'){
  try{console.log(await run((url,init)=>fetch(url,{...init,redirect:'error',signal:AbortSignal.timeout(20000)})))}
  catch{console.error('COUPON_DELIVERY_FAILED_CHECK_RECEIPT');process.exitCode=1}
}else throw Error('Use --test or --send')
