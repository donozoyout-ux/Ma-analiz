import { markets, type Fixture, type Publication } from './paper-coupon'
import { validSummary, quote } from './odds-list'

export type Pick = {
  id: string; home: string; away: string; league: string; kickoff: number
  market: keyof typeof markets; index: number; odds: number; source: 'observed' | 'manual'; observedAt: string | null
}
export type Ticket = {id:string; createdAt:number; stake:number; picks:Pick[]; result:'pending'|'won'|'lost'}
export type Wallet = {initial:number; tickets:Ticket[]}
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
  return !!p&&typeof p.id==='string'&&p.id.length>0&&typeof p.home==='string'&&typeof p.away==='string'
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
export function balance(w:Wallet){
  return w.initial+w.tickets.reduce((sum,t)=>sum-t.stake+(t.result==='won'?(estimate(t.picks,t.stake,t.createdAt)?.gross??0):0),0)
}
export function readWallet(raw:string|null):Wallet|null {
  if(raw===null)return {initial:0,tickets:[]}
  try{
    if(raw.length>400000)return null
    const w=JSON.parse(raw) as Wallet
    if(!w||!Number.isSafeInteger(w.initial)||w.initial<0||w.initial>MAX_AMOUNT||!Array.isArray(w.tickets)||w.tickets.length>50
      ||new Set(w.tickets.map(t=>t?.id)).size!==w.tickets.length)return null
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
export function settleWallet(w:Wallet,ps:Publication[],now:number):Wallet{
  let changed=false
  const tickets=w.tickets.map(t=>{
    if(t.result!=='pending')return t
    const results=t.picks.map(p=>resultOf(p,ps,now))
    const result=results.includes('lost')?'lost':results.every(r=>r==='won')?'won':'pending'
    if(result===t.result)return t
    changed=true
    return {...t,result} as Ticket
  })
  return changed?{...w,tickets}:w
}

export function chronologicalExample(fixtures:Fixture[],now:number):Pick[]{
  // Fixed selection order for a calculation example; not a ranking or prediction.
  const picks=availableFixtures(fixtures,now).flatMap(f=>{
    const pick=makePick(f,'1X2',0,now)
    return pick?[pick]:[]
  }).slice(0,2)
  return picks.length===2?picks:[]
}
