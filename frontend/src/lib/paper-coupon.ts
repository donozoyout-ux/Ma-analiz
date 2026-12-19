import { validSummary, quote, type OddsSummary } from './odds-list'

type Spec = {label:string; options:string[]; fields:string[]; group:string; metric?:string; line?:number}
function threshold(group:string, label:string, metric:string, line:number):Spec {
  return {group,label:label+' '+line+',5',metric,line,options:['Alt','Üst'],fields:[]}
}
function goals(n:number):Spec {
  return {group:'Goller',label:n+',5 gol',options:['Alt','Üst'],fields:['under_'+n+'5_goals','over_'+n+'5_goals']}
}
function yesNo(group:string,label:string,metric?:string):Spec {
  return {group,label,metric,options:['Hayır','Evet'],fields:[]}
}
export const markets = {
  '1X2': {group:'Maç sonucu', label:'Maç sonucu',options:['1','X','2'],fields:['home_win','draw','away_win']},
  HOME_MARGIN: yesNo('Maç sonucu','Ev sahibi −1,5 handikap'),
  AWAY_MARGIN: yesNo('Maç sonucu','Deplasman −1,5 handikap'),
  SCORE: {group:'Maç sonucu', label:'Doğru skor', options:Array.from({length:121},(_,i)=>Math.floor(i/11)+'-'+i%11),fields:[]},
  OVER_1_5: goals(1), OVER_2_5: goals(2), OVER_3_5: goals(3),
  BTTS: {group:'Goller',label:'Karşılıklı gol',options:['Yok','Var'],fields:['btts_no','btts_yes']},
  HALF_GOALS_05: threshold('Devreler','İlk yarı gol','half_goals',0),
  HALF_GOALS_15: threshold('Devreler','İlk yarı gol','half_goals',1),
  HALF_BTTS: yesNo('Devreler','İlk yarı karşılıklı gol','half_goals'),
  SECOND_GOALS_05: threshold('Devreler','İkinci yarı gol','second_goals',0),
  SECOND_GOALS_15: threshold('Devreler','İkinci yarı gol','second_goals',1),
  SECOND_BTTS: yesNo('Devreler','İkinci yarı karşılıklı gol','second_goals'),
  'CORNERS_OVER_8.5': threshold('Korner','Korner','corners',8),
  'CORNERS_OVER_9.5': threshold('Korner','Korner','corners',9),
  'CORNERS_OVER_10.5': threshold('Korner','Korner','corners',10),
  HOME_CORNERS_45: threshold('Korner','Ev sahibi korner','home_corners',4),
  AWAY_CORNERS_45: threshold('Korner','Deplasman korner','away_corners',4),
  HALF_CORNERS_35: threshold('Korner','İlk yarı korner','half_corners',3),
  HALF_CORNERS_45: threshold('Korner','İlk yarı korner','half_corners',4),
  SECOND_CORNERS_45: threshold('Korner','İkinci yarı korner','second_corners',4),
  'YELLOW_CARDS_OVER_3.5': threshold('Kartlar','Sarı kart','yellow',3),
  'YELLOW_CARDS_OVER_4.5': threshold('Kartlar','Sarı kart','yellow',4),
  'RED_CARDS_OVER_0.5': threshold('Kartlar','Kırmızı kart','red',0),
  HALF_YELLOW_05: threshold('Kartlar','İlk yarı sarı kart','half_yellow',0),
  HALF_YELLOW_15: threshold('Kartlar','İlk yarı sarı kart','half_yellow',1),
  HALF_RED_05: threshold('Kartlar','İlk yarı kırmızı kart','half_red',0),
  CARDS_35: threshold('Kartlar','Sarı + kırmızı kart','cards',3),
  CARDS_45: threshold('Kartlar','Sarı + kırmızı kart','cards',4),
  CARDS_55: threshold('Kartlar','Sarı + kırmızı kart','cards',5),
} satisfies Record<string,Spec>
export type Market = keyof typeof markets
export const marketKeys = Object.keys(markets) as Market[]
export const marketGroups = [...new Set(marketKeys.map(k=>markets[k].group))]
export const marketSpec = (key:Market):Spec => markets[key]
export type Fixture = {
  id: string; date: string; league_id: string; home_team: string; away_team: string
  status: string; score?: number[] | null; live_score_observed_at?: string; kickoff_time?: string; kickoff_utc?: string; schedule_conflict?: boolean; odds_summary?: OddsSummary
}
export type Publication = {
  match_id: string; league: string; home_team: string; away_team: string; kickoff: string
  created_at: string; output: Record<string, number[]> | null; data_sha256: string
  model: string; experimental?: boolean; publishable: boolean
  evaluation?: Record<string, {status: string; actual: number | null; verified: boolean}>
}
export type Leg = {
  id: string; match: string; league: string; kickoff: number; market: string; label: string
  selection: string; selectionIndex: number; probability: number; quote: number | null; quoteAt: string | null; model: string; hash: string
}
export function candidates(fixtures: Fixture[], publications: Publication[], now: number): Leg[] {
  const rows: Leg[] = []
  const occurrences = new Map<string, number>()
  fixtures.forEach(f=>occurrences.set(f.id,(occurrences.get(f.id)??0)+1))
  for (const f of fixtures) {
    const kickoff = Date.parse(f.kickoff_time ?? f.kickoff_utc ?? '')
    if (occurrences.get(f.id)!==1 || f.score != null || f.live_score_observed_at || !Number.isFinite(kickoff) || kickoff <= now || f.schedule_conflict || f.league_id === 'tr.1'
        || !['SCHEDULED','TIMED','NOT_STARTED','UPCOMING'].includes(f.status.toUpperCase())) continue
    const ps = publications.filter(p => p.match_id === f.id && p.league === f.league_id
      && p.home_team === f.home_team && p.away_team === f.away_team && Date.parse(p.kickoff) === kickoff
      && Number.isFinite(Date.parse(p.created_at)) && Date.parse(p.created_at) <= now && Date.parse(p.created_at) < kickoff
      && p.experimental === true && p.publishable === false && /^[a-f0-9]{64}$/.test(p.data_sha256))
    if (ps.length !== 1) continue
    const p = ps[0], summary = validSummary(f.odds_summary, kickoff)
    for (const [key, spec] of Object.entries(markets)) {
      const values = p.output?.[key]
      if (!Array.isArray(values) || values.length !== spec.options.length || values.some(v => !Number.isFinite(v) || v < 0 || v > 1)
        || Math.abs(values.reduce((a,b)=>a+b,0)-1)>1e-8) continue
      values.forEach((probability,index)=>{
        const price = spec.fields[index] ? quote(summary,spec.fields[index]).latest : null
        rows.push({id:f.id,match:f.home_team+' – '+f.away_team,league:f.league_id,kickoff,market:key,
          label:spec.label,selection:spec.options[index],selectionIndex:index,probability,quote:price,quoteAt:price !== null ? summary!.latest.observed_at:null,
          model:p.model,hash:p.data_sha256})
      })
    }
  }
  return rows.sort((a,b)=>a.kickoff-b.kickoff||a.id.localeCompare(b.id))
}
export function summarize(legs: Leg[], now: number) {
  if (legs.length < 2 || legs.length > 5 || new Set(legs.map(l=>l.id)).size !== legs.length
    || legs.some(l=>l.kickoff<=now||!Number.isFinite(l.kickoff))) return null
  const total = legs.every(l=>l.quote!==null && Number.isFinite(l.quote) && l.quote!>1)
    ? legs.reduce((product,l)=>product*l.quote!,1) : null
  return { count:legs.length, totalQuote:total!==null&&Number.isFinite(total)?total:null }
}

export type SavedCoupon = {id:string;createdAt:number;legs:Leg[]}
export function sampleCoupon(rows: Leg[], now: number): Leg[] {
  // A chronological model demonstration, not a profitability or safety ranking.
  const byMatch = new Map<string,Leg>()
  for (const leg of rows) {
    if (leg.market!=='1X2' || leg.kickoff<=now) continue
    const old=byMatch.get(leg.id)
    if (!old || leg.probability>old.probability) byMatch.set(leg.id,leg)
  }
  const result=[...byMatch.values()].sort((a,b)=>a.kickoff-b.kickoff||a.id.localeCompare(b.id)).slice(0,3)
  return result.length>=2?result:[]
}
export function legResult(leg: Leg, publications: Publication[], now: number) {
  if (leg.kickoff>now) return 'Bekliyor'
  const rows=publications.filter(p=>p.match_id===leg.id&&p.data_sha256===leg.hash&&p.experimental===true
    &&p.publishable===false&&p.league===leg.league&&Date.parse(p.kickoff)===leg.kickoff)
  if(rows.length!==1) return 'Doğrulama bekliyor'
  const e=rows[0].evaluation?.[leg.market]
  if(e?.status==='insufficient') return 'Yetersiz veri'
  const spec=markets[leg.market as keyof typeof markets]
  if(!spec||!e||e.verified!==true||!['correct','incorrect'].includes(e.status)
    ||typeof e.actual!=='number'||!Number.isInteger(e.actual)||e.actual<0||e.actual>=spec.options.length
    ||spec.options[leg.selectionIndex]!==leg.selection) return 'Doğrulama bekliyor'
  return e.actual===leg.selectionIndex?'Tuttu':'Tutmadı'
}
export function readSaved(raw: string|null): SavedCoupon[] {
  if(!raw||raw.length>500000) return []
  try{
    const data:unknown=JSON.parse(raw)
    if(!Array.isArray(data))return []
    return data.filter((c):c is SavedCoupon=>Boolean(c&&typeof c.id==='string'&&Number.isFinite(c.createdAt)
      &&Array.isArray(c.legs)&&c.legs.length>=2&&c.legs.length<=5
      &&new Set(c.legs.map((l:Leg)=>l?.id)).size===c.legs.length
      &&c.legs.every((l:Leg)=>l&&typeof l.id==='string'&&typeof l.match==='string'&&typeof l.league==='string'
        &&typeof l.label==='string'&&typeof l.hash==='string'&&/^[a-f0-9]{64}$/.test(l.hash)
        &&Number.isFinite(l.kickoff)&&l.kickoff>c.createdAt&&Number.isFinite(l.probability)
        &&l.probability>=0&&l.probability<=1&&markets[l.market as keyof typeof markets]?.options[l.selectionIndex]===l.selection
        &&typeof l.selection==='string'&&(l.quote===null||(Number.isFinite(l.quote)&&l.quote>1))))).slice(0,50)
  }catch{return []}
}
