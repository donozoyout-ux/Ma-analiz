'use client'

import { publishedMatch, usePublications } from './v0-predictions'
import { analysisKey, loadAnalysis, saveAnalysis } from '@/lib/analysis-cache'
import { useTracking } from './tracking'
import { calendarMarkets } from './single-pick'
import { useEffect, useState } from 'react'
import type { OddsHistory } from './odds-history'
import { validSummary, type OddsSummary } from './odds-list'
import { watchFixtureOdds } from './fixture-odds'

export type FormResult = 'G' | 'B' | 'M'
export type DayBucket = 'bugun' | 'yarin' | 'hafta' | 'arsiv'
export type Eligibility = 'uygun' | 'sinirli' | 'yetersiz'
type Fixture = {
  id: string
  date: string
  league_id: string
  league_name: string
  status: string
  kickoff_time?: string
  kickoff_utc?: string
  score?: [number, number] | null
  minute?:number
  ht?:number[]
  live_stats?:Record<string,number[]>
  live_score_status?: string
  live_score_observed_at?: string
  regulation?: [number, number]
  home_logo_url?: string
  away_logo_url?: string
  home_team: string
  away_team: string
  source_observed_at?: string
  schedule_conflict?: boolean
  display_only?: boolean
  odds_summary?: OddsSummary
  calendar_fixture?:boolean
  calendar_model?:{probabilities:Record<string,number[]>}
  recent_form?:FormResult[][]
}
type Sample = {
  form: { matches: number; form?: string[]; wins?: number }
  metrics: Record<string, { average: number | null; sample_size: number }>
}
export type Report = { technical?: string; odds_history?: OddsHistory; manifest?: string; source?: string; analysis?: {
  cards: { key: string; title: string; labels: string[]; values: number[] | null; prior?: number[]; samples: number[]; model: string }[]
  original_manifest?: string; technical_manifest?: string; model_version?: string; model_sha256?: string
  notes: string[]; elo: number[]; created_at: string
} | null; id: string; teams: { name: string; logo_url?: string; samples: Record<string, Sample> }[] }
type Partition = {
  league: string
  season: string
  blocked?: boolean
  updated: string
  counts: Record<string, number>
}
type Archive = { items: (Fixture & { league: string })[]; partitions: Partition[]; manifest: string }
type Health = {
  status?: string
  database?: string
  r2?: string
  worker?: string
  services?: Record<string, string>
}
const zone = 'Europe/Istanbul'
const ARCHIVE_VERSION = 'v105'
const clock = (v?: string) =>
  v ? new Date(v).toLocaleTimeString('tr-TR', { timeZone: zone, hour: '2-digit', minute: '2-digit' }) : '—'
export const dayKey = (offset = 0) =>
  new Date(Date.now() + offset * 86400000).toLocaleDateString('sv-SE', { timeZone: zone })
const leagues = [
  ['de.bl1', 'Bundesliga', 'Almanya'],
  ['en.pl', 'Premier League', 'İngiltere'],
  ['es.1', 'La Liga', 'İspanya'],
  ['it.1', 'Serie A', 'İtalya'],
  ['fr.1', 'Ligue 1', 'Fransa'],
  ['be.1', 'Pro League', 'Belçika'],
  ['tr.1', 'Süper Lig', 'Türkiye'],
  ['en.2','Championship','İngiltere'], ['nl.1','Eredivisie','Hollanda'],
  ['pt.1','Primeira Liga','Portekiz'], ['en.3','League One','İngiltere'], ['en.4','League Two','İngiltere'],
  ['de.2','2. Bundesliga','Almanya'], ['sco.1','İskoçya Premiership','İskoçya'], ['gr.1','Super League','Yunanistan'],
  // V110 (account-holder request 2027-01-01): every European first division the
  // Bzzoiro catalog covers, plus the second tiers of the biggest nations.
  ['at.1','Avusturya Bundesliga','Avusturya'], ['cz.1','Çekya 1. Lig','Çekya'],
  ['dk.1','Danimarka Superliga','Danimarka'], ['fi.1','Finlandiya Veikkausliiga','Finlandiya'],
  ['pl.1','Polonya Ekstraklasa','Polonya'], ['ro.1','Romanya Superliga','Romanya'],
  ['sk.1','Slovakya Super Liga','Slovakya'], ['se.1','İsveç Allsvenskan','İsveç'],
  ['ch.1','İsviçre Super League','İsviçre'], ['no.1','Norveç Eliteserien','Norveç'],
  ['bg.1','Bulgaristan Parva Liga','Bulgaristan'],
  ['it.2','Serie B','İtalya'], ['fr.2','Ligue 2','Fransa'], ['nl.2','Eerste Divisie','Hollanda'],
  ['pt.2','Liga Portugal 2','Portekiz'], ['es.2','Segunda División','İspanya'],
  ['tr.2','Türkiye 1. Lig','Türkiye'], ['sco.2','İskoçya Championship','İskoçya'],
  ['uefa.cl', 'Şampiyonlar Ligi', 'Avrupa'],
  ['uefa.el', 'Avrupa Ligi', 'Avrupa'],
  ['uefa.ecl', 'Konferans Ligi', 'Avrupa'],
]
const team = (name: string) => ({
  name,
  short: name
    .replace(/^(?:\d+\.\s*|FC |AFC |CF |SC |VfB |SV |TSG )+/i, '')
    .replace(/[^\p{L}]/gu, '')
    .slice(0, 3)
    .toUpperCase(),
  form: [] as FormResult[],
  logoUrl: undefined as string | undefined,
})
function adapt(row: Fixture, day: DayBucket) {
  const p=Date.parse(row.kickoff_time??row.kickoff_utc??'')>Date.now()?row.calendar_model?.probabilities:undefined
  const ms=p?.['1X2']
  const values=[ms?.[0],p?.['OVER_2.5']?.[1],p?.BTTS?.[1]]

  const preview = calendarMarkets(p)
  const league = leagues.find((l) => l[0] === row.league_id)
  return {
    id: row.id,
    ...(row.odds_summary ? {oddsSummary:row.odds_summary} : {}),
    leagueKey: row.league_id,
    experimental: false,
    displayOnly: row.display_only === true,
    rawOdds: values.map(v=>v&&v>0?Number((1/v).toFixed(2)):null),
    calendarFixture:row.calendar_fixture===true,
    kickoff: Date.parse(row.kickoff_time ?? row.kickoff_utc ?? ''),
    model: '—',
    markets: {} as Record<string, number | null>,
    day,
    iso: row.date,
    date: new Date(row.date + 'T12:00:00Z').toLocaleDateString('tr-TR', {
      day: 'numeric',
      month: 'short',
      timeZone: zone,
    }),
    time: clock(row.kickoff_time ?? row.kickoff_utc),
    league: league?.[1] ?? row.league_name ?? row.league_id,
    country: league?.[2] ?? '—',
    home: {...team(row.home_team),logoUrl:row.home_logo_url,form:row.recent_form?.[0]??[]},
    away: {...team(row.away_team),logoUrl:row.away_logo_url,form:row.recent_form?.[1]??[]},
    score: row.live_score_observed_at ? row.score ?? undefined : row.score ?? row.regulation,
    minute:row.minute, ht:row.ht, liveStats:row.live_stats,
    liveScoreStatus: row.live_score_status,
    liveScoreObservedAt: row.live_score_observed_at,
    status: /^(POSTPONED|REPLACED|CANCELLED|CANCELED)$/.test(row.status)
      ? 'ertelendi'
      : /^(LIVE|IN_PLAY|HT|IN_PROGRESS|1ST_HALF|2ND_HALF|HALFTIME|EXTRA_TIME|PENALTIES)$/.test(row.status)
      ? 'canli'
      : /^(FINISHED|FINAL|FT|SOURCE_SCORE_REPORTED)$/.test(row.status)
        ? 'tamamlandi'
        : 'yaklasan',
    eligibility: (preview.probs?'uygun':'sinirli') as Eligibility,
    ...preview,
    frozenPick: undefined as {label:string;percent:number}|undefined,
    technicalState: undefined as string | undefined,
    reportState: 'pending' as 'pending'|'ready'|'failed',
    cardAverages: [null, null] as (number | null)[],
    corners: [null, null] as (number | null)[],
    note: row.display_only ? 'Kaynak fikstürü · henüz imzalı tahmin kaydı yok.' : 'Maç öncesi model çıktısı bekleniyor.',
  }
}
export type Match = ReturnType<typeof adapt>
const requests = new Map<string, { time: number; promise: Promise<unknown> }>()
export function read<T>(path: string): Promise<T> {
  for (const [key, entry] of requests) if (Date.now() - entry.time >= 60000) requests.delete(key)
  const cacheKey = ARCHIVE_VERSION + ':' + path
  const old = requests.get(cacheKey)
  if (old && Date.now() - old.time < 60000) return old.promise as Promise<T>
  const promise = fetch('/api/v1/' + path, { cache: 'no-store', signal: AbortSignal.timeout(/^(fixtures\/daily\?|local-archive\/[^/?]+\?day=)/.test(path) ? 60000 : 12000) })
    .then((r) => {
      if (!r.ok) throw Error(String(r.status))
      return r.json()
    })
    .catch((e) => {
      if (requests.get(cacheKey)?.promise === promise) requests.delete(cacheKey)
      throw e
    })
  requests.set(cacheKey, { time: Date.now(), promise })
  return promise
}
function savedProfile(match: Match) {
  return loadAnalysis<Report>(analysisKey(match, 'profile'), r =>
    r.id === match.id && r.teams.length === 2 && r.teams[0].name === match.home.name &&
    r.teams[1].name === match.away.name && r.teams.every(t => !!t.samples['all-5'].form))
}

export function reportFor(match: Match, refresh = false) {
  // Only calendar profiles have no separate live odds or published analysis.
  if (!refresh && match.calendarFixture) {
    const cached = savedProfile(match)
    if (cached) return Promise.resolve(cached)
  }
  const suffix = match.day === 'arsiv' ? '' : '?day=' + match.iso
  const path = 'local-archive/' + encodeURIComponent(match.id) + suffix
  if (refresh) requests.delete(ARCHIVE_VERSION + ':' + path)
  return read<Report>(path).then((data) => {
    if (
      data.id !== match.id ||
      data.teams.length !== 2 ||
      data.teams[0].name !== match.home.name ||
      data.teams[1].name !== match.away.name
    )
      throw Error('Kimlik doğrulanamadı')
    const enriched = withReport(match, data)
    if ((!data.technical || data.technical === 'IDLE') &&
        [...enriched.corners, ...enriched.cardAverages].every(n => n != null)) {
      saveAnalysis(analysisKey(match, 'profile'), match.kickoff, {id:data.id, teams:data.teams, source:data.source})
    }
    return data
  })
}
export function withReport(match: Match, data: Report): Match {
  if (data.id !== match.id || data.teams.length !== 2 || data.teams[0].name !== match.home.name || data.teams[1].name !== match.away.name) return match
  const samples = data.teams.map((t) => t.samples['all-5'])
  const averages = (label:string) => data.teams.map(t=>{
    const metric=['all-10','all-20','all-5'].map(key=>t.samples[key]?.metrics[label])
      .find(v=>v && v.sample_size>=5 && v.average!=null && Number.isFinite(v.average) && v.average>=0)
    return metric && metric.sample_size>=5 && metric.average!=null && Number.isFinite(metric.average) ? metric.average : null
  })
  const form = (index: number) =>
    (samples[index].form.form ?? []).map((v) => ({ W: 'G', D: 'B', L: 'M' })[v] as FormResult).filter(Boolean)
  return {
    ...match,
    home: { ...match.home, form: form(0), logoUrl: data.teams[0].logo_url ?? match.home.logoUrl },
    away: { ...match.away, form: form(1), logoUrl: data.teams[1].logo_url ?? match.away.logoUrl },
    eligibility: samples.every((s) => s.form.matches >= 5) ? 'uygun' : 'yetersiz',
    technicalState:data.technical,
    reportState:data.technical === 'LOADING' ? 'pending' : 'ready',
    corners: averages('Korner'),
    cardAverages: averages('Tüm kartlar'),
    note: match.leagueKey.startsWith('uefa.') ? 'Bzzoiro · Aynı UEFA turnuvasındaki arşiv maçları. Güncel geçmiş analizi; yayımlanmış tahmin değildir.' : 'Bzzoiro · Maç gününden önceki sonuçlar. İstatistikler güncel arşivden hesaplandı.',
  }
}
export function useFeed(detail = false, week = false) {
  const publications = usePublications()
  const tracking=useTracking()
  const [days, setDays] = useState<Record<string, Fixture[]>>({})
  const [archive, setArchive] = useState<Archive>()
  const [health, setHealth] = useState<Health>()
  const [reportErrors,setReportErrors]=useState<Record<string,boolean>>({})
  const [reports, setReports] = useState<Record<string, Report>>({})
  const [failed, setFailed] = useState(false)
  const [tomorrowFailed, setTomorrowFailed] = useState(false)
  const [oddsStatuses,setOddsStatuses]=useState<Record<number,string>>({})
  const [leagueCoverage,setLeagueCoverage]=useState<Record<number,Record<string,string>>>({})
  useEffect(() => {
    let active = true
    const watches:(()=>void)[]=[]
    const full = detail && !['/mac-analisti', '/oran-analizi', '/oran-analizi/maclar'].includes(location.pathname)
    for (const offset of week ? [0, 1, 2, 3, 4, 5, 6] : detail ? [0, 1] : [0]) {
      const day = dayKey(offset)
      const odds=['/','/oran-analizi','/oran-analizi/maclar'].includes(location.pathname)&&offset<=1
      if(odds){
        watches.push(watchFixtureOdds<Fixture>(day,body=>{
          if(!active)return
          const rows=body.matches.filter(f=>f.date===day&&!f.schedule_conflict)
            .sort((a,b)=>Date.parse(a.kickoff_time??a.kickoff_utc??'')-Date.parse(b.kickoff_time??b.kickoff_utc??''))
          setDays(prev=>({...prev,[offset]:rows}))
          setOddsStatuses(prev=>({...prev,[offset]:body.odds_refresh==='LOADING'?'LOADING':body.odds_status??'NO_PIN'}))
          setLeagueCoverage(prev=>({...prev,[offset]:Object.fromEntries((body.league_coverage??[]).map(r=>[r.league_id,r.status]))}))
          if(offset===0)setFailed(false)
          else setTomorrowFailed(false)
        },()=>{if(!offset)setFailed(true);else setTomorrowFailed(true)}))
        continue
      }
      read<{ matches: Fixture[];odds_status?:string;league_coverage?:{league_id:string;status:string}[] }>('fixtures/daily?day=' + day)
        .then(async (body) => {
          const rows = body.matches
            .filter((m) => m.date === day && !m.schedule_conflict)
            .sort((a, b) => Date.parse(a.kickoff_time??a.kickoff_utc??'')-Date.parse(b.kickoff_time??b.kickoff_utc??''))
          if (!active) return
          setDays((prev) => ({ ...prev, [offset]: rows }))
          setLeagueCoverage(prev=>({...prev,[offset]:Object.fromEntries((body.league_coverage??[]).map(r=>[r.league_id,r.status]))}))
          if (!full || offset > 1) return
          const pending: Match[] = []
          const restored: Record<string, Report> = {}
          for (const row of rows) {
            const match = adapt(row,offset?'yarin':'bugun')
            const cached = savedProfile(match)
            if (cached) restored[row.id] = cached
            else pending.push(match)
          }
          if (Object.keys(restored).length) setReports(prev=>({...prev,...restored}))

          // Requeue slow enrichments without blocking any other fixture.
          const load = async (match: Match, attempt = 0) => {
            if (!active) return
            try {
              const data = await reportFor(match, attempt > 0)
              if (!active) return
              const waiting = data.technical === 'LOADING'
              setReports(prev=>({...prev,[match.id]:waiting && attempt >= 12
                ? {...data,technical:'PAUSED'} : data}))
              if (waiting && attempt < 12) {
                const timer = window.setTimeout(()=>void load(match, attempt+1), 30000)
                watches.push(()=>window.clearTimeout(timer))
              }
            } catch {
              if (active && attempt<2) {
                const timer=window.setTimeout(()=>void load(match,attempt+1),4000*(attempt+1))
                watches.push(()=>window.clearTimeout(timer))
              } else if (active) {
                setReportErrors(prev=>({...prev,[match.id]:true}))
                setReports(prev=>{
                  const next = {...prev}
                  if(next[match.id])next[match.id]={...next[match.id],technical:'PAUSED'}
                  return next
                })
              }
            }
          }
          const worker = async (queue: Match[], visibleOnly=false) => {
            while (active && queue.length) {
              const visible = new Set(Array.from(document.querySelectorAll<HTMLElement>('[data-fixture-id]'))
                .filter(el => {
                  const rect = el.getBoundingClientRect()
                  return rect.height > 0 && rect.bottom > 0 && rect.top < window.innerHeight
                }).map(el=>el.dataset.fixtureId))
              const i = queue.findIndex(m => visible.has(m.id))
              if (visibleOnly && i < 0) return
              await load(queue.splice(Math.max(i,0),1)[0])
            }
          }
          // Calendar profiles are local. A stalled archive read must not block them.
          const archiveQueue = pending.filter(m=>!m.calendarFixture)
          // Reserve one lane for scrolling past slow archive requests.
          if (archiveQueue.length && offset === 0) {
            let busy = false
            const prioritize = async () => {
              if (busy || !active || !archiveQueue.length) return
              busy = true
              try { await worker(archiveQueue, true) } finally { busy = false }
            }
            window.addEventListener('scroll', prioritize, {passive:true})
            watches.push(()=>window.removeEventListener('scroll', prioritize))
          }
          await Promise.all([worker(pending.filter(m=>m.calendarFixture)),
            ...Array.from({length:offset?1:2},()=>worker(archiveQueue))])
        })
        .catch(() => {
          if (active && !offset) setFailed(true)
          if (active && offset === 1) setTomorrowFailed(true)
        })
    }
    if ((detail && location.pathname !== '/oran-analizi/maclar') || location.pathname === '/arsiv' || location.pathname === '/mac-analisti')
      read<Archive>('local-archive')
        .then((a) => {
          if (active) setArchive(a)
        })
        .catch(() => {})
    // Refresh the display only; do not repeat the historical analysis requests.
    const timer = window.setInterval(() => {
      if (!active || document.hidden || watches.length) return
      const day = dayKey()
      read<{matches:Fixture[];odds_status?:string;league_coverage?:{league_id:string;status:string}[]}>('fixtures/daily?day='+day)
        .then(body=>{
          if(!active)return
          setDays(prev=>({...prev,0:body.matches.filter(m=>m.date===day&&!m.schedule_conflict)
            .sort((a,b)=>Date.parse(a.kickoff_time??a.kickoff_utc??'')-Date.parse(b.kickoff_time??b.kickoff_utc??''))}))
          setLeagueCoverage(prev=>({...prev,0:Object.fromEntries((body.league_coverage??[]).map(r=>[r.league_id,r.status]))}))
          setFailed(false)
        }).catch(()=>{
          if(active)setDays(prev=>({...prev,0:(prev[0]??[]).map(r=>r.live_score_observed_at?{...r,live_score_status:'STALE'}:r)}))
        })
    },65000)
    read<Health>('health')
      .then((h) => {
        if (active) setHealth(h)
      })
      .catch(() => {})
    return () => {
      active = false
      watches.forEach(stop=>stop())
      window.clearInterval(timer)
    }
  }, [detail, week])
  const today = (days[0] ?? []).map((row) => {
    const m = publishedMatch(adapt(row, 'bugun'), publications)
    const pick=tracking?.decisions?.[m.id]
    if(pick&&pick.home===m.home.name&&pick.away===m.away.name&&pick.league===m.leagueKey&&Date.parse(pick.kickoff)===m.kickoff)
      m.frozenPick={label:pick.label,percent:pick.percent}
    if(reportErrors[m.id])m.reportState='failed'
    return reports[m.id] ? withReport(m, reports[m.id]) : m
  })
  const later = [2, 3, 4, 5, 6].flatMap((i) => (days[i] ?? []).map((r) => adapt(r, 'hafta')))
  const tomorrow = (days[1] ?? []).map((r) => {
    const m = publishedMatch(adapt(r, 'yarin'), publications)
    if(reportErrors[m.id])m.reportState='failed'
    return reports[m.id] ? withReport(m, reports[m.id]) : m
  })
  const past = (archive?.items ?? []).map((r) => adapt({ ...r, league_id: r.league, status: 'FINISHED' }, 'arsiv'))
  const parts = archive?.partitions.filter((p) => !p.blocked) ?? []
  const updated = clock(
    days[0]
      ?.map((r) => r.source_observed_at)
      .filter(Boolean)
      .sort()
      .at(-1),
  )
  const services = [
    ['FastAPI', health?.status],
    ['PostgreSQL', health?.database],
    ['Cloudflare R2', health?.r2],
    ['Maç sağlayıcı', health?.services?.provider],
    ['Oran sağlayıcı', health?.services?.odds],
    ['Groq', health?.services?.groq],
  ].map(([name, value]) => ({
    name,
    status: serviceState(value),
    checked: '—',
    uptime: '—',
    note: value ?? 'Veri bekleniyor',
  }))
  return {
    publications,
    today,
    tomorrow,
    loaded: !!days[0],
    tomorrowLoaded: !!days[1],
    tomorrowFailed,
    oddsStatuses,
    leagueCoverage,
    failed,
    updated,
    services,
    parts,
    archive,
    weekTotal: Object.keys(days).length === 7 ? today.length + tomorrow.length + later.length : null,
    matches: [...today, ...tomorrow, ...later, ...past],
    date: days[0] ? new Date().toLocaleDateString('tr-TR', { timeZone: zone, dateStyle: 'long' }) : '—',
    leagues: leagues.map(([key, name, country]) => {
      const rows = today.filter((m) => m.league === name)
      return {
        key,
        name,
        country,
        code: key.slice(0, 2).toUpperCase(),
        today: rows.length || '—',
        eligible: rows.filter((r) => r.eligibility === 'uygun').length || '—',
        status: rows.length ? 'Aktif' : 'Bekleniyor',
        avgGoals: null,
        avgCorners: null,
      }
    }),
  }
}
function serviceState(value?: string): 'saglikli' | 'uyari' | 'hata' | 'bilinmiyor' {
  if (['READY', 'OK', 'CONNECTED', 'HEALTHY', 'VERIFIED_SNAPSHOT'].includes(value?.toUpperCase() ?? '')) return 'saglikli'
  if (value === 'ERROR') return 'hata'
  if (value?.toUpperCase() === 'DEGRADED') return 'uyari'
  return 'bilinmiyor'
}
export function oddsRows(matches: Match[], length: number, short = false) {
  return Array.from({ length }, (_, i) => {
    const m = matches[i]
    return {
      match: m
        ? short
          ? m.home.short + ' – ' + m.away.short
          : m.home.name + ' – ' + m.away.name
        : 'Veri bekleniyor',
      market: ['1X2 · Ev', 'Over 2.5', 'KG Var'][i % 3],
      market_p: m ? validSummary(m.oddsSummary,m.kickoff)?.latest.odds[['home_win','over_25_goals','btts_yes'][i%3]]??null:null,
      model_p: m?.rawOdds[i % 3] ?? null,
    }
  })
}

export type PredictionRecord = {
  id: string
  date: string
  match: string
  league: string
  market: string
  pick: string
  prob: number
  result: string
  status: 'eksik' | 'kazandi' | 'kaybetti' | 'bekliyor' | 'degerlendirildi'
  model: string
  publishedAt: string
  hash: string
}

export const ANALYSIS_MARKETS = [
  ['1x2', '1X2 değerlendirmesi', 'Ev sahibi'],
  ['o25', 'Over 2.5 gol', 'Üst'],
  ['btts', 'Karşılıklı gol (BTTS)', 'Var'],
  ['c95', 'Korner 9.5 üst', 'Üst'],
  ['y35', 'Sarı kart 3.5 üst', 'Üst'],
  ['r05', 'Kırmızı kart 0.5 üst', 'Üst'],
].map(([key, title, valueLabel]) => ({
  key,
  title,
  valueLabel,
  value: null as number | null,
  confidence: '—',
  data: 'Bekleniyor',
  model: '—',
  desc: 'Doğrulanmış model çıktısı bekleniyor.',
}))

export const PERF_MARKETS = ANALYSIS_MARKETS.map((m) => ({
  market: m.title,
  model: '—',
  records: '—',
  accuracy: null as number | null,
  brier: null as number | null,
  logloss: null as number | null,
  status: 'Bekleniyor',
}))
export const MODEL_SELECTION = PERF_MARKETS.map((m) => ({
  market: m.market,
  primary: '—',
  fallback: '—',
  reason: 'Veri bekleniyor',
}))
export const MODELS = [
  {
    name: 'Dixon-Coles',
    use: 'Skor dağılımı ve maç sonucu',
    markets: ['1X2', 'BTTS'],
    desc: 'Düşük skorlu sonuçlar için bağımlılık düzeltmesi yapan çift Poisson modeli. Zaman ağırlıklı.',
    status: 'Bekleniyor',
    brier: [] as number[],
  },
  {
    name: 'Elo Poisson',
    use: 'Toplam gol beklentisi',
    markets: ['Over 2.5'],
    desc: 'Takım Elo puanlarından türetilen hücum/savunma gücü ile Poisson gol dağılımı.',
    status: 'Bekleniyor',
    brier: [] as number[],
  },
  {
    name: 'Frequency',
    use: 'Olay sıklığı temel oranı',
    markets: ['Korner', 'Kırmızı kart'],
    desc: 'Takım ve lig bazlı ampirik frekanslar. Karşılaştırma tabanı olarak da kullanılır.',
    status: 'Bekleniyor',
    brier: [] as number[],
  },
  {
    name: 'Negative Binomial',
    use: 'Aşırı yayılımlı sayımlar',
    markets: ['Korner', 'Sarı kart'],
    desc: 'Varyansın ortalamadan büyük olduğu korner ve kart sayımları için Poisson alternatifi.',
    status: 'Bekleniyor',
    brier: [] as number[],
  },
  {
    name: 'Recency destekli',
    use: 'Güncel form ağırlıklandırması',
    markets: ['Sarı kart', 'Tüm marketler'],
    desc: 'Üstel yarı ömür ile son maçlara daha fazla ağırlık verir; teknik direktör değişimlerine duyarlı.',
    status: 'Bekleniyor',
    brier: [] as number[],
  },
]

export const JOBS = [
  'fixtures.sync',
  'archive.validate',
  'stats.ingest.bzzoiro',
  'bulletin.publish',
  'predictions.freeze',
  'model.calibrate.negbin',
].map((name) => ({ name, time: '—', detail: 'İş kaydı bekleniyor', duration: '—', status: 'bilinmiyor' as const }))

export function useArchiveTable() {
  const { parts, archive } = useFeed()
  const total = parts.reduce((sum, p) => sum + p.counts.regulation, 0)
  const filled = parts.reduce((sum, p) => sum + Object.values(p.counts).reduce((a, b) => a + b, 0), 0)
  const ARCHIVE_ROWS = parts.map((p) => {
    const pct = (key: string) => Math.round((100 * p.counts[key]) / p.counts.regulation)
    return {
      league: leagues.find((l) => l[0] === p.league)?.[1] ?? p.league,
      season: p.season,
      matches: p.counts.regulation,
      score: pct('regulation'),
      corners: pct('corners'),
      yellow: pct('yellow_cards'),
      red: pct('red_cards'),
      htCorners: pct('first_half_corners'),
      source: 'Bzzoiro',
      license: 'Bzzoiro',
    }
  })
  const SOURCES = ['OpenFootball', 'OpenLigaDB', 'Bzzoiro', 'Diğer okuma kaynakları'].map((name) => {
    const active = name === 'Bzzoiro' && !!archive?.manifest
    return {
      name,
      scope: active ? 'Skor, korner, kart ve ilk yarı korner verileri' : 'Arşiv kapsamı doğrulanmadı',
      license: active ? 'Bzzoiro' : '—',
      usage: active ? 'SHA-256 doğrulandı' : 'Bekleniyor',
      lastSync: active
        ? clock(
            parts
              .map((p) => p.updated)
              .sort()
              .at(-1),
          )
        : '—',
      tone: active ? ('positive' as const) : ('neutral' as const),
    }
  })
  return { ARCHIVE_ROWS, SOURCES, total, coverage: total ? '%' + ((100 * filled) / (5 * total)).toFixed(1) : '—' }
}
