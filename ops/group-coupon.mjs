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
// engine (ce22555f) stays frozen; calibration lives here. Refreshed 2026-12-30 from
// the post-backfill report (pin 1921e501, 13032 matches): calibrated ranking beats
// raw out-of-sample on 2026-27 (flexible legs 43.5% vs 35.2%; shipped 3->4 spec
// 38.1% vs 37.1%, small-sample noisy). League filter and probability gate stay
// rejected on evidence. Experiment: reports/V10.9_STRATEGIES_post-backfill_20261230.md.
// Regenerate CAL after every backtest run:
//   cd backend && python scripts/v109_strategies.py --emit-calibration
// V10.9 feedback loop: calibrated leg probabilities fitted offline from the verified
// archive backtest (pin 1921e501bc78e745a89930397647e671e189b98a7e4b4670bba66a8178b6ec81) via backend/scripts/v109_strategies.py --emit-calibration
// (13032 matches). The engine's raw 1X2 probabilities understate home sides and overstate
// away sides (validated out-of-sample on 2026-27); goal markets calibrate within ~1.3pp.
// bucket = floor(p/0.05) clamped to 0..19; missing bucket -> prior; shrinkage k=20.
// Regenerate after every backtest run; keep this table and the experiment report in sync.
const CAL={"1X2:0":{"b":{"1":0.3249,"10":0.6043,"11":0.6454,"12":0.7374,"13":0.8026,"14":0.674,"15":0.5766,"16":0.4629,"2":0.1901,"3":0.1992,"4":0.2401,"5":0.308,"6":0.3632,"7":0.4283,"8":0.4808,"9":0.5372},"prior":0.4361},"1X2:1":{"b":{"2":0.1904,"3":0.1626,"4":0.2488,"5":0.2674,"6":0.2574,"7":0.2344,"8":0.2426},"prior":0.2547},"1X2:2":{"b":{"1":0.1995,"10":0.4641,"11":0.6113,"12":0.6574,"13":0.6132,"14":0.5329,"15":0.4302,"2":0.073,"3":0.1237,"4":0.1571,"5":0.2235,"6":0.2552,"7":0.3064,"8":0.3637,"9":0.4248},"prior":0.3092},"BTTS:0":{"b":{"10":0.4817,"11":0.5093,"12":0.4884,"13":0.5021,"14":0.5264,"15":0.5066,"4":0.329,"5":0.3286,"6":0.4096,"7":0.4186,"8":0.4512,"9":0.4686},"prior":0.4579},"BTTS:1":{"b":{"10":0.5316,"11":0.5488,"12":0.5814,"13":0.5904,"14":0.6714,"15":0.671,"4":0.4934,"5":0.4736,"6":0.4979,"7":0.5116,"8":0.4911,"9":0.5177},"prior":0.5421},"OVER_1_5:0":{"b":{"0":0.2217,"1":0.1201,"10":0.3462,"12":0.2459,"2":0.1784,"3":0.1916,"4":0.2243,"5":0.2528,"6":0.2744,"7":0.286,"8":0.2789,"9":0.2566},"prior":0.2327},"OVER_1_5:1":{"b":{"10":0.7434,"11":0.7211,"12":0.714,"13":0.7256,"14":0.7478,"15":0.7751,"16":0.8082,"17":0.8223,"18":0.8799,"19":0.7783,"7":0.7541,"9":0.6538},"prior":0.7673},"OVER_2_5:0":{"b":{"10":0.492,"11":0.4982,"12":0.55,"13":0.5643,"14":0.5147,"15":0.5271,"16":0.4923,"17":0.4699,"2":0.4447,"3":0.4199,"4":0.2533,"5":0.3472,"6":0.3862,"7":0.4165,"8":0.4354,"9":0.4709},"prior":0.4669},"OVER_2_5:1":{"b":{"10":0.5285,"11":0.5646,"12":0.5835,"13":0.6138,"14":0.6528,"15":0.7467,"16":0.5801,"17":0.5553,"2":0.5301,"3":0.5077,"4":0.4729,"5":0.4853,"6":0.4357,"7":0.45,"8":0.5015,"9":0.5088},"prior":0.5331},"OVER_3_5:0":{"b":{"10":0.6197,"11":0.6197,"12":0.6456,"13":0.692,"14":0.7144,"15":0.7365,"16":0.7744,"17":0.7727,"18":0.7697,"19":0.693,"5":0.6637,"7":0.6268,"8":0.5467,"9":0.5327},"prior":0.6969},"OVER_3_5:1":{"b":{"0":0.307,"1":0.2303,"10":0.4698,"11":0.4533,"12":0.3732,"14":0.3363,"2":0.2273,"3":0.2264,"4":0.2627,"5":0.2857,"6":0.3082,"7":0.3544,"8":0.38,"9":0.3794},"prior":0.3031}};
const calibrate=(market,index,p)=>{const e=CAL[market+':'+index];if(!e)return p
  const b=e.b[Math.min(Math.max(Math.floor(p/0.05),0),19)];return b==null?e.prior:b}
// V110 (account-holder feedback 2027-01-01): one coupon per day was
// structurally monotone - combine() always takes the highest-probability
// legs, so the same BTTS/over-2.5/home-favorite markets dominated every slip
// and the user saw zero variety. Now each market family gets its own themed
// coupon (goals / BTTS / match result), each with its own 3-4 odds window,
// delivered as sections of one message. UEFA competitions stay out: their
// archive depth is thin (2026-27 only) and the account holder reports the CL
// segment as the worst. First-half, corner and card coupons need engine
// markets plus first-half score data - tracked as follow-ups, not here.
const THEMES=[
  {theme:'gol',title:'⚽ Gol kuponu',markets:new Set(['OVER_1_5','OVER_2_5','OVER_3_5'])},
  {theme:'kg',title:'🔁 KG kuponu',markets:new Set(['BTTS'])},
  {theme:'sonuc',title:'🎯 Sonuç kuponu',markets:new Set(['1X2'])}
]
const EXCLUDED_LEAGUES=new Set(['uefa.cl','uefa.el','uefa.ecl'])
// V110 technical coupons (account-holder request 2027-01-02): corners, cards and
// first-half corners. Bzzoiro quotes NO price for these markets, so the slip
// carries model-implied fair odds (1/probability) taken from the model's own
// historical metric rates, with source:"model" - the title marker and the Model %
// line keep the attribution honest. Same 3-4 odds window and 3-4 leg spec as the
// priced themes. Settlement reads corners/cards from coupon-final technical=1.
const TECH_THEMES=[
  {theme:'korner',market:'KORNERS_8_5',title:'🔷 Korner kuponu (model oranı)',metric:'corners',over:'over8',label:'Korner 8,5'},
  {theme:'kart',market:'CARDS_3_5',title:'🟨 Kart kuponu (model oranı)',metric:'cards',over:'over3',label:'Kart 3,5'},
  {theme:'ilk_yari_korner',market:'HALF_CORNERS_3_5',title:'⏱️ İlk yarı korner (model oranı)',metric:'half_corners',over:'over3',label:'İlk yarı korner 3,5'}
]
const round4=n=>Math.round(n*10000)/10000
function technicalGroups(models,now,theme){
  // One Alt/Üst pair per match at model-implied fair odds; combine() picks the
  // 3-4 matches whose product lands in the 3-4 window. Mirrors the engine's
  // metric-market rate blend (average of the two teams' historical rates) and
  // its n>=5 sample floor.
  const groups=[]
  for(const m of models){
    if(!Array.isArray(m.metrics)||m.metrics.length!==2)continue
    const kickoff=Date.parse(m.kickoff)
    if(!(kickoff>now+15*60000)||date(kickoff)!==day)continue
    const ns=m.metrics.map(t=>t&&t[theme.metric]&&t[theme.metric].n)
    const rates=m.metrics.map(t=>t&&t[theme.metric]&&t[theme.metric][theme.over])
    if(!ns.every(n=>Number.isInteger(n)&&n>=5&&n<=10))continue
    if(!rates.every(r=>Number.isFinite(r)&&r>0&&r<1))continue
    const pOver=(rates[0]+rates[1])/2
    if(!(pOver>0.02&&pOver<0.98))continue
    const pUnder=1-pOver
    const base={id:m.id,home:m.home,away:m.away,league:m.league,kickoff,
      market:theme.market,label:theme.label,source:'model'}
    groups.push([
      {...base,index:0,optionName:'Alt',odds:round4(1/pUnder),model:{probability:pUnder}},
      {...base,index:1,optionName:'Üst',odds:round4(1/pOver),model:{probability:pOver}}
    ])
  }
  return groups
}
function select(fixtures,models,now){
  const offers=marketOffers(fixtures,models,now).filter(o=>o.observed &&
    o.fixture.date===day && date(o.observed.kickoff)===day && o.observed.kickoff>now+15*60000 &&
    !EXCLUDED_LEAGUES.has(o.fixture.league_id))
  const engineProb=new Map(offers.map(o=>[[o.fixture.id,o.market,o.index].join('|'),o.model.probability]))
  const calibrated=offers.map(o=>({...o,model:{...o.model,probability:calibrate(o.market,o.index,o.model.probability)}}))
  // Spec (2026-12-21): 3–4 matches, total odds 3–4, the most probable ones.
  // V10.9: "most probable" ranks by calibrated probability; the slip keeps the
  // engine's own probabilities for honest source attribution. V110: applied
  // per theme, so every coupon stays inside its own market family.
  const coupons=[]
  for(const t of THEMES){
    const groups=pricedRows(calibrated.filter(o=>t.markets.has(o.market)),now)
    const three=combine(groups,3,3.5,true)
    const picked=three.length?three:combine(groups,4,3.5,true)
    if(!picked.length)continue
    coupons.push({theme:t.theme,title:t.title,
      picks:picked.map(p=>{const raw=engineProb.get([p.id,p.market,p.index].join('|'))
        return raw==null?p:{...p,model:{...p.model,probability:raw}}})})
  }
  // V110 technical themes append to the same slip; each keeps its own window.
  for(const t of TECH_THEMES){
    const groups=technicalGroups(models,now,t)
    const three=combine(groups,3,3.5,true)
    const picked=three.length?three:combine(groups,4,3.5,true)
    if(!picked.length)continue
    coupons.push({theme:t.theme,title:t.title,picks:picked})
  }
  return coupons
}
const clean=s=>s.replace(/[\p{Cc}\p{Cf}\p{Zl}\p{Zp}]/gu,' ').slice(0,80)
function message(coupons){
  const lines=['⚽ Maç Analisti · Günün kuponları',day+' · TSİ','']
  for(const c of coupons){
    const total=c.picks.reduce((a,p)=>a*p.odds,1)
    assert.ok(c.picks.length>=3&&c.picks.length<=4&&total>=3&&total<=4)
    lines.push(c.title,
      ...c.picks.map(p=>clock(p.kickoff)+'  '+clean(p.home)+' – '+clean(p.away)+'\n'+
        (markets[p.market]?markets[p.market].label:p.label)+' · '+
        (markets[p.market]?markets[p.market].options[p.index]:p.optionName)+'  |  '+fmt(p.odds)+
        '  |  Model %'+(100*p.model.probability).toLocaleString('tr-TR',{maximumFractionDigits:1})+'\n'),
      'Toplam oran '+fmt(total),'')
  }
  return [...lines,'Bzzoiro · Oranlar değişebilir. Simülasyon sonucu garanti etmez.',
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
  const coupons=select(feed.matches,models.items,Date.now())
  if(!coupons.length)return 'NO_ELIGIBLE_COUPON'
  const text=message(coupons)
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
  // V110 slip shape: {day, locked, coupons:[{theme, picks}]} - one entry per
  // themed coupon; ops/v107.py validates each coupon separately.
  if(process.argv[2]==='--send' && process.env.V107_SLIP)
    writeFileSync(process.env.V107_SLIP,JSON.stringify({day,locked,coupons}),{flag:'wx',mode:0o600})
  await record(root+'receipt.json','SENT')
  return 'SENT'
}

if(process.argv[2]==='--test'){
  const now=Date.parse(day+'T08:00:00+03:00')
  const time=new Date(now-60000).toISOString(),kickoff=new Date(now+3600000).toISOString()
  // Odds cover all three theme families so each themed coupon is buildable:
  // gol 3x1.5=3.375, kg 3x1.5=3.375, sonuc 3x1.5=3.375 (all inside 3-4).
  const obs={provider_last_polled_at:time,observed_at:time,
    odds:{over_15_goals:1.5,btts_yes:1.5,home_win:1.5,draw:3.6,away_win:6.0}}
  const fixtures=['a','b','c'].map(id=>({id,date:day,status:'SCHEDULED',league_id:'en.pl',home_team:id,away_team:'away'+id,
    kickoff_time:kickoff,odds_summary:{first:obs,latest:obs,observations:1,distinct_polls:1}}))
  const models=fixtures.map(f=>({id:f.id,home:f.home_team,away:f.away_team,league:f.league_id,kickoff,
    sample:[10,10],latest:['2025-01-01','2025-01-02'],simulation:{trials:10000,outcomes:[5000,3000,2000],btts:6000,over25:5000,over15:8000}}))
  const original=Date.now
  Date.now=()=>now
  const coupons=select(fixtures,models,now)
  assert.equal(coupons.length,3)
  assert.deepEqual(coupons.map(c=>c.theme),['gol','kg','sonuc'])
  const text=message(coupons)
  assert.match(text,/3,375/)
  assert.equal(select(fixtures,models,now+3600000).length,0)
  assert.equal(select(fixtures,[],now).length,0)
  assert.equal(select(fixtures.slice(0,2),models,now).length,0)
  // V110: UEFA competitions never enter coupons (thin archive, worst segment).
  const uefaFixtures=fixtures.map(f=>({...f,league_id:'uefa.cl'}))
  const uefaModels=models.map(m=>({...m,league:'uefa.cl'}))
  assert.equal(select(uefaFixtures,uefaModels,now).length,0)
  // V110 technical coupons: corners/cards/half-corners from model metrics at
  // model-implied odds. over-rate ~0.645 -> odds ~1.5504, 3 legs -> ~3.73 (in 3-4).
  const techTeam=o=>({corners:{n:8,over8:o,over9:o,over10:o},cards:{n:8,over3:o,over4:o,over5:o},
    half_corners:{n:8,over3:o,over4:o}})
  const techModels=models.map(m=>({...m,metrics:[techTeam(0.64),techTeam(0.65)]}))
  const techCoupons=select(fixtures,techModels,now)
  assert.equal(techCoupons.length,6)
  assert.deepEqual(techCoupons.map(c=>c.theme),['gol','kg','sonuc','korner','kart','ilk_yari_korner'])
  const techText=message(techCoupons)
  assert.match(techText,/Korner 8,5 · Üst/)
  assert.match(techText,/Kart 3,5 · Üst/)
  assert.match(techText,/İlk yarı korner 3,5 · Üst/)
  const korner=techCoupons.find(c=>c.theme==='korner')
  assert.ok(korner.picks.every(p=>p.source==='model'),'technical legs are model-implied')
  const ktotal=korner.picks.reduce((a,p)=>a*p.odds,1)
  assert.ok(ktotal>=3&&ktotal<=4,'technical coupon stays in the odds window')
  // Metrics absent -> no technical coupons (priced themes only).
  assert.equal(select(fixtures,models,now).length,3)
  // V10.9: the slip keeps engine probabilities; calibration only ranks selection.
  assert.match(text,/Model %80\n/)
  assert.doesNotMatch(text,/Model %80,/)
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
  // Only the gol family has odds here (1.4^3=2.74<3 forces the 4-leg path).
  const coupons4=select(four,models4,now)
  assert.equal(coupons4.length,1)
  assert.equal(coupons4[0].theme,'gol')
  assert.equal(coupons4[0].picks.length,4)
  assert.match(message(coupons4),/3,8416/)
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
}else if(process.argv[2]==='--dryrun'){
  // V110 read-only preview: print the themed coupons --send would deliver.
  // Never touches Telegram, claims or the slip. Verify before a production run.
  const feed=await read('fixtures/daily?day='+day+'&odds=true')
  const models=await read('coupon-models?day='+day)
  console.log('Bulletin',feed.matches?.length,'models',models.items?.length,models.state)
  if(models.state!=='READY'||!Array.isArray(feed.matches)||!Array.isArray(models.items))throw Error()
  const coupons=select(feed.matches,models.items,Date.now())
  if(!coupons.length){console.log('NO_ELIGIBLE_COUPON');process.exit(0)}
  console.log(message(coupons))
}else throw Error('Use --test, --send or --dryrun')
