/** Market observations are independent of frozen model probabilities. */
export type OddsObservation = {observed_at:string;provider_last_polled_at:string;odds:Record<string,number|null>}
export type OddsHistory = {status:string;source?:string;kickoff?:string;observations:OddsObservation[]}
export const MARKET_FIELDS:Record<string,{labels:string[];fields:string[];title:string}> = {
  '1x2':{labels:['1','X','2'],fields:['home_win','draw','away_win'],title:'Maç sonucu'},
  o15:{labels:['Alt','Üst'],fields:['under_15_goals','over_15_goals'],title:'1,5 gol'},
  o25:{labels:['Alt','Üst'],fields:['under_25_goals','over_25_goals'],title:'2,5 gol'},
  o35:{labels:['Alt','Üst'],fields:['under_35_goals','over_35_goals'],title:'3,5 gol'},
  btts:{labels:['Yok','Var'],fields:['btts_no','btts_yes'],title:'Karşılıklı gol'},
}
export function price(v:unknown):number|null {
  return typeof v==='number'&&Number.isFinite(v)&&v>1?v:null
}
export function observations(history:OddsHistory|undefined,kickoff:number):OddsObservation[]{
  if(history?.status!=='AVAILABLE'||history.source!=='bzzoiro_consensus'||!Number.isFinite(kickoff)||Date.parse(history.kickoff??'')!==kickoff||!Array.isArray(history.observations)||history.observations.length>256)return []
  const valid=history.observations.filter(r=>r&&r.odds&&Number.isFinite(Date.parse(r.observed_at))&&
    Number.isFinite(Date.parse(r.provider_last_polled_at))&&Date.parse(r.provider_last_polled_at)<=Date.parse(r.observed_at)&&Date.parse(r.observed_at)<kickoff&&Date.parse(r.observed_at)<=Date.now())
  if(valid.length!==history.observations.length||valid.some((r,i)=>i>0&&Date.parse(r.observed_at)<=Date.parse(valid[i-1].observed_at)))return []
  return valid
}
export function marketSnapshot(rows:OddsObservation[],key:string,labels:string[]){
  const spec=MARKET_FIELDS[key]
  if(!spec||labels.length!==spec.labels.length||labels.some((l,i)=>l!==spec.labels[i])||!rows.length)return null
  const latest=rows[rows.length-1]
  const current=spec.fields.map(k=>price(latest.odds[k]))
  const first=spec.fields.map(k=>{for(const r of rows){const p=price(r.odds[k]);if(p!==null)return p}return null})
  const inv=current.every(p=>p!==null)?current.map(p=>1/p!):null
  const sum=inv?.reduce((a,b)=>a+b,0)??null
  const normalized=inv&&sum&&sum>0?inv.map(p=>p/sum):null
  return {first,current,normalized,sum,observedAt:latest.observed_at,polledAt:latest.provider_last_polled_at}
}
export function inRange(rows:OddsObservation[],range:string){
  if(range==='all'||!rows.length)return rows
  const end=Date.parse(rows[rows.length-1].observed_at), hours=Number(range)
  return [6,12,24].includes(hours)?rows.filter(r=>Date.parse(r.observed_at)>=end-hours*3600000):rows
}
