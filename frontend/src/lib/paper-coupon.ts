import { validSummary, quote, type OddsSummary } from './odds-list'

export const markets = {
  '1X2': { label: 'Maç sonucu', options: ['1', 'X', '2'], fields: ['home_win', 'draw', 'away_win'] },
  OVER_2_5: { label: '2,5 gol', options: ['Alt', 'Üst'], fields: ['under_25_goals', 'over_25_goals'] },
  BTTS: { label: 'Karşılıklı gol', options: ['Yok', 'Var'], fields: ['btts_no', 'btts_yes'] },
  'CORNERS_OVER_9.5': { label: '9,5 korner', options: ['Alt', 'Üst'], fields: [] },
  'YELLOW_CARDS_OVER_3.5': { label: '3,5 sarı kart', options: ['Alt', 'Üst'], fields: [] },
  'RED_CARDS_OVER_0.5': { label: '0,5 kırmızı kart', options: ['Alt', 'Üst'], fields: [] },
}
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
