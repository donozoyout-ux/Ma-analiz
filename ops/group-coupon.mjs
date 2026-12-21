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

function select(fixtures,models,now){
  const offers=marketOffers(fixtures,models,now).filter(o=>o.observed &&
    o.fixture.date===day && date(o.observed.kickoff)===day && o.observed.kickoff>now+15*60000)
  const groups=pricedRows(offers,now)
  // Spec (2026-12-21): 3–4 matches, total odds 3–4, the most probable ones.
  // combine(count=N, strictDaily) returns the probability-maximising path
  // whose total odds land inside [3,4]; prefer exactly 3 legs, fall back to 4.
  const three=combine(groups,3,3.5,true)
  return three.length?three:combine(groups,4,3.5,true)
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
