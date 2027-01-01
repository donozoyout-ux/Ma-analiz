'use client'

import { useEffect, useState } from 'react'
import { read, type Match, type PredictionRecord } from './data'

const keys: Record<string, string> = {
  '1x2': '1X2',
  o25: 'OVER_2_5',
  btts: 'BTTS',
  c95: 'CORNERS_OVER_9.5',
  y35: 'YELLOW_CARDS_OVER_3.5',
  r05: 'RED_CARDS_OVER_0.5',
}
type Publication = {
  match_id: string
  model: string
  created_at: string
  kickoff: string
  publishable: boolean
  output: Record<string, number[]> | null
  data_sha256: string
  experimental?: boolean
  home_team: string
  away_team: string
  league: string
  evaluation?: Record<string, { status: string; actual: number | null; verified: boolean; pick: number }>
}
type Score = {
  provisional_total?: number; provisional_correct?: number; matches: number; total: number; correct: number; incorrect: number; pending: number; insufficient: number
  log_loss: number | null; brier: number | null; accuracy: number | null
}
type Summary = { model: string; league: string; publishable: boolean; markets: Record<string, Score> }

export function usePublications() {
  const [items, set] = useState<Publication[]>([])
  useEffect(() => {
    read<{ predictions: Publication[]; status: string }>('v6/daily/predictions?recent=true')
      .then((body) => {
        set(
          body.predictions.filter(
            (p) => (p.publishable === true || (body.status === 'EXPERIMENTAL' && p.experimental && p.publishable === false))
              && p.output && Date.parse(p.created_at) < Date.parse(p.kickoff),
          ),
        )
      })
      .catch(() => set([]))
  }, [])
  return items
}

function probabilities(p: Publication, key: string) {
  const values = p.output?.[keys[key]]
  if (
    !Array.isArray(values) ||
    values.length !== (key === '1x2' ? 3 : 2) ||
    values.some((x) => !Number.isFinite(x) || x < 0 || x > 1) ||
    Math.abs(values.reduce((a, b) => a + b, 0) - 1) > 1e-8
  )
    return
  return values.map((x) => Math.round(100 * x))
}

export function publishedMatch(match: Match, items: Publication[]): Match {
  const rows = items.filter((p) => p.match_id === match.id && p.home_team === match.home.name &&
    p.away_team === match.away.name && Date.parse(p.kickoff) === match.kickoff)
  if (rows.length !== 1) return match
  const p = rows[0]
  const result = probabilities(p, '1x2')
  const markets = Object.fromEntries(Object.keys(keys).map((k) => [k, probabilities(p, k)?.at(-1) ?? null]))
  return {
    ...match,
    rawOdds: ['1x2', 'o25', 'btts'].map(key => {
      const probability = probabilities(p, key) && p.output?.[keys[key]][key === '1x2' ? 0 : 1]
      return probability && probability > 0 ? Number((1 / probability).toFixed(2)) : null
    }),
    model: p.model,
    experimental: p.experimental === true,
    note: p.experimental ? 'Deneysel · Maç başlamadan kaydedilen olasılıklar.' : match.note,
    markets,
    probs: result ? { h: result[0], d: result[1], a: result[2] } : null,
    over25: markets.o25,
    btts: markets.btts,
  }
}

export const leagueNames: Record<string, string> = {
  all: 'Tümü', 'tr.1': 'Süper Lig', 'en.2': 'Championship', 'nl.1': 'Eredivisie', 'de.bl1': 'Bundesliga', 'en.pl': 'Premier League', 'es.1': 'La Liga',
  'it.1': 'Serie A', 'fr.1': 'Ligue 1', 'be.1': 'Pro League', 'pt.1': 'Primeira Liga', 'en.3': 'League One', 'en.4': 'League Two',
  'de.2': '2. Bundesliga', 'sco.1': 'İskoçya Premiership', 'gr.1': 'Super League',
  'at.1': 'Avusturya Bundesliga', 'cz.1': 'Çekya 1. Lig', 'dk.1': 'Danimarka Superliga', 'fi.1': 'Finlandiya Veikkausliiga',
  'pl.1': 'Polonya Ekstraklasa', 'ro.1': 'Romanya Superliga', 'sk.1': 'Slovakya Super Liga', 'se.1': 'İsveç Allsvenskan',
  'ch.1': 'İsviçre Super League', 'no.1': 'Norveç Eliteserien', 'bg.1': 'Bulgaristan Parva Liga',
  'it.2': 'Serie B', 'fr.2': 'Ligue 2', 'nl.2': 'Eerste Divisie', 'pt.2': 'Liga Portugal 2',
  'es.2': 'Segunda División', 'tr.2': 'Türkiye 1. Lig', 'sco.2': 'İskoçya Championship',
}

type MainResult = {
  correct: number; incorrect: number; measured: number; accuracy: number | null
  pending: number; excluded: number; legacy: number
}
type MainReport = { overall: MainResult; leagues: Record<string, MainResult> }

export function usePerformance(days: number, league: string) {
  const [data, set] = useState<{ days: number; models: Summary[]; primary?: MainReport }>()
  const models = data?.days === days ? data.models : []
  const report = data?.days === days ? data.primary : undefined
  const primary = league === 'Tümü' ? report?.overall :
    Object.entries(report?.leagues ?? {}).find(([id]) => (leagueNames[id] ?? id) === league)?.[1]
  useEffect(() => {
    let current = true
    read<{ models: Summary[]; status: string; primary?: MainReport }>('v6/daily/performance?days=' + days)
      .then((body) => {
        if (current) set({ days, primary: body.primary, models: body.models.filter((m) => m.publishable ||
          (body.status === 'EXPERIMENTAL' && m.publishable === false)) })
      })
      .catch(() => { if (current) set(undefined) })
    return () => { current = false }
  }, [days])
  const leagues = [...new Set(['Tümü', ...models.map((m) => leagueNames[m.league] ?? m.league)])]
  const scores = models.filter((m) => (leagueNames[m.league] ?? m.league) === league).flatMap((m) => Object.entries(m.markets).map(([market, s]) => ({
    ...s, market, records: s.total.toLocaleString('tr-TR'),
    accuracy: s.accuracy == null ? null : s.accuracy * 100, logloss: s.log_loss,
    status: s.correct + ' doğru · ' + s.incorrect + ' yanlış · ' + s.pending + ' bekliyor · ' + s.insufficient + ' eksik',
    model: m.model,
  })))
  return { scores, leagues, primary }
}

export function useRecords(days = 90, league = 'Tümü'): PredictionRecord[] {
  const publications = usePublications()
  const rows: PredictionRecord[] = []
  const start = new Date(Date.now() - (days - 1) * 86400000).toLocaleDateString('sv-SE', { timeZone: 'Europe/Istanbul' })
  for (const p of publications) {
    if (league !== 'Tümü' && (leagueNames[p.league] ?? p.league) !== league) continue
    if (new Date(p.created_at).toLocaleDateString('sv-SE', { timeZone: 'Europe/Istanbul' }) < start) continue
    for (const [key, market] of Object.entries(keys)) {
      const values = probabilities(p, key)
      if (!values) continue
      const evaluation = p.evaluation?.[market]
      const labels = key === '1x2' ? ['1', 'X', '2'] : key === 'btts' ? ['Yok', 'Var'] : ['Alt', 'Üst']
      const index = evaluation?.pick ?? values.indexOf(Math.max(...values))
      const outcome = evaluation?.status
      rows.push({
        id: [p.match_id, p.model, key].join('/'),
        model: (p.experimental ? 'Deneysel · ' : '') + p.model,
        match: p.home_team + ' – ' + p.away_team,
        league: p.league, prob: values[index], market, pick: labels[index],
        date: new Date(p.kickoff).toLocaleDateString('tr-TR', { timeZone: 'Europe/Istanbul' }),
        publishedAt: new Date(p.created_at).toLocaleString('tr-TR', { timeZone: 'Europe/Istanbul' }),
        result: evaluation?.actual == null ? '—' : labels[evaluation.actual] + (evaluation.verified ? '' : ' (tek kaynak)'),
        hash: p.data_sha256.slice(0, 8) + '…',
        status: outcome === 'correct' ? 'kazandi' : outcome === 'incorrect' ? 'kaybetti' :
          outcome === 'insufficient' ? 'eksik' : 'bekliyor',
      })
    }
  }
  return rows
}


type Backtest = {
  counts: { train: number; validation: number; test: number }
  validation_start: string
  model: string
  scores: { test: Record<string, Score & { ece: number | null }> }
}

export function useBacktest() {
  const [test, set] = useState<Backtest>()
  useEffect(() => {
    read<Backtest>('v6/daily/backtest').then(set).catch(() => set(undefined))
  }, [])
  return test
}
