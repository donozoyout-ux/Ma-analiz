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
  status: string; kickoff_time?: string; kickoff_utc?: string; schedule_conflict?: boolean; odds_summary?: OddsSummary
}
export type Publication = {
  match_id: string; league: string; home_team: string; away_team: string; kickoff: string
  created_at: string; output: Record<string, number[]> | null; data_sha256: string
  model: string; experimental?: boolean; publishable: boolean
}
export type Leg = {
  id: string; match: string; league: string; kickoff: number; market: string; label: string
  selection: string; probability: number; quote: number | null; quoteAt: string | null; model: string; hash: string
}
export function candidates(fixtures: Fixture[], publications: Publication[], now: number): Leg[] {
  const rows: Leg[] = []
  for (const f of fixtures) {
    const kickoff = Date.parse(f.kickoff_time ?? f.kickoff_utc ?? '')
    if (!Number.isFinite(kickoff) || kickoff <= now || f.schedule_conflict || f.league_id === 'tr.1'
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
          label:spec.label,selection:spec.options[index],probability,quote:price,quoteAt:price !== null ? summary!.latest.observed_at:null,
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
