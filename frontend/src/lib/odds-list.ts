import type { OddsObservation } from './odds-history'
const price=(v:unknown):number|null=>typeof v==='number'&&Number.isFinite(v)&&v>1?v:null
export type OddsSummary={first:OddsObservation;latest:OddsObservation;observations:number;distinct_polls:number}
export const LIST_FIELDS:Record<string,string[]>={ms:['home_win','draw','away_win'],au25:['under_25_goals','over_25_goals'],kg:['btts_yes','btts_no']}
export function validSummary(s:OddsSummary|undefined,kickoff:number):OddsSummary|null{
  if(!s||!Number.isFinite(kickoff)||!Number.isInteger(s.observations)||!Number.isInteger(s.distinct_polls)||s.distinct_polls<1||s.observations<s.distinct_polls||s.observations>256)return null
  if(!s.first?.odds||!s.latest?.odds)return null
  const a=Date.parse(s.first.observed_at),b=Date.parse(s.latest.observed_at),p=Date.parse(s.first.provider_last_polled_at),q=Date.parse(s.latest.provider_last_polled_at)
  if(![a,b,p,q].every(Number.isFinite)||p>a||q>b||a>b||p>q||b>=kickoff||b>Date.now()||(s.observations===1)!==(a===b)||(s.distinct_polls===1)!==(p===q))return null
  if(s.distinct_polls===1&&Object.keys(s.first.odds).some(k=>s.first.odds[k]!==s.latest.odds[k]))return null
  return s
}
export function quote(s:OddsSummary|null,field:string){
  const first=price(s?.first.odds[field]),latest=price(s?.latest.odds[field])
  const change=s&&s.distinct_polls>=2&&first!==null&&latest!==null ? (latest/first-1)*100 : null
  return {first,latest,change:change!==null&&Number.isFinite(change)?change:null}
}
export function movers<T extends {id:string;kickoff:number;oddsSummary?:OddsSummary}>(matches:T[],market:string){
  const changes=matches.flatMap(match=>{const s=validSummary(match.oddsSummary,match.kickoff);return (LIST_FIELDS[market]??[]).flatMap((field,index)=>{const q=quote(s,field);return q.change!==null&&Math.abs(q.change)>=0.005?[{match,index,field,change:q.change,first:q.first!,latest:q.latest!}]:[]})})
  const tie=(a:typeof changes[number],b:typeof changes[number])=>a.match.id.localeCompare(b.match.id)||a.index-b.index
  return {down:changes.filter(q=>q.change<0).sort((a,b)=>a.change-b.change||tie(a,b)).slice(0,5),up:changes.filter(q=>q.change>0).sort((a,b)=>b.change-a.change||tie(a,b)).slice(0,5)}
}
