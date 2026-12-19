import { markets, type Fixture, type Publication } from './paper-coupon'
import { validSummary, quote } from './odds-list'

export type Pick = {
  id: string; home: string; away: string; league: string; kickoff: number
  model?: {probability:number;sample:number[];latest:string[]}
  outcome?: 'won'|'lost'
  proof?: 'R2'|'BZZOIRO_FINAL'
  market: keyof typeof markets; index: number; odds: number; source: 'observed' | 'manual'; observedAt: string | null
}
export type Ticket = {id:string; createdAt:number; stake:number; picks:Pick[]; result:'pending'|'won'|'lost'}
export type Wallet = {initial:number; added?:number; tickets:Ticket[]}
export const emptyWallet:Wallet={initial:0,tickets:[]}
export const MAX_AMOUNT=100_000_000 // kuruş
const MAX_RETURN=1_000_000_000_000
export function moneyInput(raw:string):number|null {
  const clean=raw.trim().replace(',','.')
  if(!/^\d{1,7}(\.\d{1,2})?$/.test(clean))return null
  const n=Math.round(Number(clean)*100)
  return Number.isSafeInteger(n)&&n>0&&n<=MAX_AMOUNT?n:null
}
export function decimalOdds(raw:string):number|null {
  const clean=raw.trim().replace(',','.')
  if(!/^\d{1,4}(\.\d{1,4})?$/.test(clean))return null
  const n=Number(clean)
  return n>1&&n<=1000?n:null
}
export function availableFixtures(fixtures:Fixture[],now:number){
  const counts=new Map<string,number>()
  fixtures.forEach(f=>counts.set(f.id,(counts.get(f.id)??0)+1))
  return fixtures.filter(f=>counts.get(f.id)===1&&typeof f.id==='string'&&f.id.length>0
    &&typeof f.home_team==='string'&&typeof f.away_team==='string'&&typeof f.league_id==='string'
    &&f.score==null&&!f.live_score_observed_at&&!f.schedule_conflict&&f.league_id!=='tr.1'
    &&typeof f.status==='string'&&['SCHEDULED','TIMED','NOT_STARTED','UPCOMING'].includes(f.status.toUpperCase())
    &&Date.parse(f.kickoff_time??f.kickoff_utc??'')>now)
    .sort((a,b)=>Date.parse(a.kickoff_time??a.kickoff_utc??'')-Date.parse(b.kickoff_time??b.kickoff_utc??'')||a.id.localeCompare(b.id))
}
export function makePick(f:Fixture,market:keyof typeof markets,index:number,now:number,manual?:string):Pick|null {
  if(!availableFixtures([f],now).length||!markets[market]?.options[index])return null
  const kickoff=Date.parse(f.kickoff_time??f.kickoff_utc??'')
  const summary=validSummary(f.odds_summary,kickoff)
  const field=markets[market].fields[index]
  const observed=field?quote(summary,field).latest:null
  const observedAt=summary&&Date.parse(summary.latest.observed_at)<=now?summary.latest.observed_at:null
  const rounded=observed!==null&&observedAt?decimalOdds(observed.toFixed(4)):null
  const odds=manual===undefined?rounded:decimalOdds(manual)
  if(odds===null)return null
  return {id:f.id,home:f.home_team,away:f.away_team,league:f.league_id,kickoff,market,index,odds,
    source:manual===undefined?'observed':'manual',observedAt:manual===undefined?observedAt:null}
}
function validPick(p:Pick,createdAt:number):boolean{
  return !!p&&(p.outcome===undefined||(['won','lost'].includes(p.outcome)&&['R2','BZZOIRO_FINAL'].includes(p.proof??'')))
    &&(p.model===undefined||(Number.isFinite(p.model.probability)&&p.model.probability>=0&&p.model.probability<=1
      &&Array.isArray(p.model.sample)&&p.model.sample.length===2&&p.model.sample.every(x=>Number.isInteger(x)&&x>=5&&x<=10)
      &&Array.isArray(p.model.latest)&&p.model.latest.length===2&&p.model.latest.every(x=>typeof x==='string')))
    &&typeof p.id==='string'&&p.id.length>0&&typeof p.home==='string'&&typeof p.away==='string'
    &&typeof p.league==='string'&&Number.isFinite(p.kickoff)&&p.kickoff>createdAt
    &&Number.isInteger(p.index)&&Object.prototype.hasOwnProperty.call(markets,p.market)&&!!markets[p.market]?.options[p.index]
    &&typeof p.odds==='number'&&decimalOdds(String(p.odds))===p.odds
    &&((p.source==='manual'&&p.observedAt===null)||(p.source==='observed'&&typeof p.observedAt==='string'
      &&Number.isFinite(Date.parse(p.observedAt))&&Date.parse(p.observedAt)<=createdAt))
}
export function estimate(picks:Pick[],stake:number,now:number){
  if(!Number.isSafeInteger(stake)||stake<=0||stake>MAX_AMOUNT||picks.length<1||picks.length>5
    ||new Set(picks.map(p=>p.id)).size!==picks.length||picks.some(p=>!validPick(p,now)))return null
  // Multiply fixed-point decimal odds and round the return once to the nearest kuruş.
  const numerator=picks.reduce((p,l)=>p*BigInt(Math.round(l.odds*10000)),BigInt(1))
  const denominator=picks.reduce(p=>p*BigInt(10000),BigInt(1))
  const gross=Number((BigInt(stake)*numerator+denominator/BigInt(2))/denominator)
  if(!Number.isSafeInteger(gross)||gross>MAX_RETURN)return null
  return {totalOdds:Number(numerator)/Number(denominator),gross,net:gross-stake}
}
// Leave headroom for 50 maximum ticket returns and the initial credit.
const MAX_ADDED = Number.MAX_SAFE_INTEGER - 50 * MAX_RETURN - MAX_AMOUNT
export function funded(w:Wallet) {
  return w.initial + (w.added ?? 0)
}
export function addCredit(w:Wallet, amount:number):Wallet|null {
  if (!Number.isSafeInteger(amount) || amount <= 0 || amount > MAX_AMOUNT) return null
  if (!w.initial && !w.tickets.length) return {...w,initial:amount}
  const added = (w.added ?? 0) + amount
  return added <= MAX_ADDED ? {...w,added} : null
}
export function balance(w:Wallet){
  return funded(w)+w.tickets.reduce((sum,t)=>sum-t.stake+(t.result==='won'?(estimate(t.picks,t.stake,t.createdAt)?.gross??0):0),0)
}
export function readWallet(raw:string|null):Wallet|null {
  if(raw===null)return {initial:0,tickets:[]}
  try{
    if(raw.length>400000)return null
    const w=JSON.parse(raw) as Wallet
    if(!w||!Number.isSafeInteger(w.initial)||w.initial<0||w.initial>MAX_AMOUNT||!Array.isArray(w.tickets)||w.tickets.length>50
      ||new Set(w.tickets.map(t=>t?.id)).size!==w.tickets.length)return null
    if(w.added!==undefined && (!Number.isSafeInteger(w.added)||w.added<0||w.added>MAX_ADDED))return null
    if(w.tickets.some(t=>!t||typeof t.id!=='string'||!Number.isFinite(t.createdAt)||!Array.isArray(t.picks)
      ||t.picks.some(p=>!p)||!['pending','won','lost'].includes(t.result)||!estimate(t.picks,t.stake,t.createdAt)))return null
    return balance(w)>=0?w:null
  }catch{return null}
}
export function addTicket(w:Wallet,t:Ticket):Wallet|null{
  if(t.result!=='pending'||!estimate(t.picks,t.stake,t.createdAt)||w.tickets.length>=50
    ||w.tickets.some(r=>r.id===t.id)||t.stake>balance(w))return null
  return {...w,tickets:[t,...w.tickets]}
}
function resultOf(p:Pick,ps:Publication[],now:number):'won'|'lost'|'pending'{
  if(p.kickoff>now)return 'pending'
  const matching=ps.filter(r=>r.match_id===p.id&&r.home_team===p.home&&r.away_team===p.away&&r.league===p.league
    &&Date.parse(r.kickoff)===p.kickoff&&Number.isFinite(Date.parse(r.created_at))&&Date.parse(r.created_at)<p.kickoff
    &&r.experimental===true&&r.publishable===false&&/^[a-f0-9]{64}$/.test(r.data_sha256))
  if(matching.length!==1)return 'pending'
  const e=matching[0].evaluation?.[p.market]
  if(!e||e.verified!==true||!['correct','incorrect'].includes(e.status)||typeof e.actual!=='number'
    ||!Number.isInteger(e.actual)||!markets[p.market].options[e.actual])return 'pending'
  return e.actual===p.index?'won':'lost'
}
export type Final={id:string;home:string;away:string;league:string;kickoff:string;score:number[];source:string}
function scoreResult(p:Pick,final:Final|undefined,now:number){
  if(!final||final.source!=='BZZOIRO_FINAL'||final.id!==p.id||final.home!==p.home||final.away!==p.away||
    final.league!==p.league||Date.parse(final.kickoff)!==p.kickoff||p.kickoff+10800000>now||
    !Array.isArray(final.score)||final.score.length!==2||!final.score.every(n=>Number.isInteger(n)&&n>=0&&n<=100))return
  const [a,b]=final.score
  const actual=p.market==='1X2'?(a>b?0:a===b?1:2):p.market==='BTTS'?Number(a*b>0):p.market==='OVER_2_5'?Number(a+b>2):null
  if(actual!==null)return actual===p.index?'won':'lost'
}
export function settleWallet(w:Wallet,ps:Publication[],now:number,finals:Final[]=[]):Wallet{
  let changed=false
  const tickets=w.tickets.map(t=>{
    const picks=t.picks.map((p):Pick=>{
      if(p.outcome)return p
      const verified=resultOf(p,ps,now)
      if(verified!=='pending')return {...p,outcome:verified,proof:'R2'}
      const matched=finals.filter(f=>f.id===p.id)
      const outcome=matched.length===1?scoreResult(p,matched[0],now):undefined
      return outcome?{...p,outcome,proof:'BZZOIRO_FINAL'}:p
    })
    if(picks.every((p,i)=>p===t.picks[i]))return t
    const result=t.result!=='pending'?t.result:picks.some(p=>p.outcome==='lost')?'lost':picks.every(p=>p.outcome==='won')?'won':'pending'
    changed=true
    return {...t,picks,result} as Ticket
  })
  return changed?{...w,tickets}:w
}

export function accuracy(results:('pending'|'won'|'lost')[]){
  const won=results.filter(x=>x==='won').length,lost=results.filter(x=>x==='lost').length
  return {won,lost,pending:results.length-won-lost,rate:won+lost?won/(won+lost):null}
}

export function chronologicalExample(fixtures:Fixture[],now:number):Pick[]{
  // Fixed selection order for a calculation example; not a ranking or prediction.
  const picks=availableFixtures(fixtures,now).flatMap(f=>{
    const pick=makePick(f,'1X2',0,now)
    return pick?[pick]:[]
  }).slice(0,2)
  return picks.length===2?picks:[]
}

export type Projection={id:string;home:string;away:string;league:string;kickoff:string;sample:number[];latest:string[];
  simulation:{trials:number;outcomes:number[];over25:number;btts:number}}
export type Rated=Pick&{model:NonNullable<Pick['model']>}
export function ratedRows(fixtures:Fixture[],models:Projection[],now:number){
  const groups:Rated[][]=[]
  for(const f of availableFixtures(fixtures,now)){
    const hits=models.filter(m=>m.id===f.id)
    const m=hits[0],s=m?.simulation
    const time=Date.parse(f.kickoff_time??f.kickoff_utc??'')
    const stamp=Date.parse(f.odds_summary?.latest.provider_last_polled_at??'')
    if(hits.length!==1||m.home!==f.home_team||m.away!==f.away_team||m.league!==f.league_id||
      time!==Date.parse(m.kickoff)||!Number.isFinite(stamp)||now-stamp>8*3600000||stamp>now||
      !Array.isArray(m.sample)||m.sample.length!==2||!m.sample.every(n=>Number.isInteger(n)&&n>=5&&n<=10)||
      !Array.isArray(m.latest)||m.latest.length!==2||!m.latest.every(d=>typeof d==='string'&&d<f.date)||
      s?.trials!==10000||!Array.isArray(s.outcomes)||s.outcomes.length!==3||s.outcomes.reduce((a,b)=>a+b,0)!==s.trials||
      ![...s.outcomes,s.over25,s.btts].every(n=>Number.isInteger(n)&&n>=0&&n<=s.trials))continue
    const picks:Rated[]=[]
    for(const market of ['1X2','OVER_2_5','BTTS'] as const){
      const counts=market==='1X2'?s.outcomes:market==='BTTS'?[s.trials-s.btts,s.btts]:[s.trials-s.over25,s.over25]
      counts.forEach((count,i)=>{
        const p=makePick(f,market,i,now)
        if(p)picks.push({...p,model:{probability:count/s.trials,sample:m.sample,latest:m.latest}})
      })
    }
    if(picks.length)groups.push(picks)
  }
  return groups
}

export function chance(picks:Pick[]){
  return picks.length&&picks.every(p=>p.model)?picks.reduce((v,p)=>v*p.model!.probability,1):null
}

// Bounded search over separate events. Keep the most probable path per log-odds bin.
export function combine(groups:Rated[][],count:number,target:number,strictDaily=false){
  const paths=Array.from({length:6},()=>new Map<number,{odds:number;prob:number;picks:Rated[]}>())
  paths[0].set(0,{odds:1,prob:1,picks:[]})
  for(const group of groups){
    for(let n=count||5;n>=1;n--){
      for(const prev of paths[n-1].values())for(const p of group){
        if(prev.picks.some(v=>v.id===p.id))continue
        const odds=prev.odds*p.odds,prob=prev.prob*p.model.probability
        if(strictDaily&&odds>4)continue
        const bin=strictDaily&&odds>=3?10000:Math.floor(Math.log(odds)*100)
        const old=paths[n].get(bin)
        if(!old||prob>old.prob)paths[n].set(bin,{odds,prob,picks:[...prev.picks,p]})
      }
    }
  }
  const options=paths.slice(1).flatMap((m,i)=>count&&i+1!==count?[]:[...m.values()])
  const distance=(v:number)=>Math.abs(Math.log(v/target))
  if(strictDaily)return options.filter(o=>o.odds>=3&&o.odds<=4)
    .sort((a,b)=>b.prob-a.prob||distance(a.odds)-distance(b.odds))[0]?.picks??[]
  const near=options.filter(o=>Math.abs(o.odds/target-1)<=.1)
  return (near.length?near.sort((a,b)=>b.prob-a.prob||distance(a.odds)-distance(b.odds)):
    options.sort((a,b)=>distance(a.odds)-distance(b.odds)||b.prob-a.prob))[0]?.picks??[]
}
