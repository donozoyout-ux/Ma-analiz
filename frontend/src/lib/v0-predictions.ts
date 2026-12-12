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
  evaluated_markets: string[]
}
type Score = { matches: number; log_loss: number; brier: number; accuracy: number }
type Summary = { model: string; publishable: boolean; markets: Record<string, Score> }

export function usePublications() {
  const [items, set] = useState<Publication[]>([])
  useEffect(() => {
    read<{ predictions: Publication[] }>('v6/daily/predictions')
      .then((body) => {
        set(
          body.predictions.filter(
            (p) => p.publishable === true && p.output && Date.parse(p.created_at) < Date.parse(p.kickoff),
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
  const rows = items.filter((p) => p.match_id === match.id)
  if (rows.length !== 1) return match
  const p = rows[0]
  const result = probabilities(p, '1x2')
  const markets = Object.fromEntries(Object.keys(keys).map((k) => [k, probabilities(p, k)?.at(-1) ?? null]))
  return {
    ...match,
    model: p.model,
    markets,
    probs: result ? { h: result[0], d: result[1], a: result[2] } : null,
    over25: markets.o25,
    btts: markets.btts,
  }
}

export function usePerformance(days: number) {
  const [models, set] = useState<Summary[]>([])
  useEffect(() => {
    let current = true
    read<{ models: Summary[] }>('v6/daily/performance?days=' + days)
      .then((body) => {
        if (current) set(body.models.filter((m) => m.publishable === true))
      })
      .catch(() => {
        if (current) set([])
      })
    return () => {
      current = false
    }
  }, [days])
  return models.flatMap((m) =>
    Object.entries(m.markets)
      .filter(([, s]) => s.matches > 0 && [s.accuracy, s.brier, s.log_loss].every(Number.isFinite))
      .map(([market, s]) => ({
        market,
        records: s.matches.toLocaleString('tr-TR'),
        accuracy: s.accuracy * 100,
        brier: s.brier,
        logloss: s.log_loss,
        status: 'Ölçüldü',
        model: m.model,
      })),
  )
}

export function useRecords() {
  const publications = usePublications()
  const [records, set] = useState<PredictionRecord[]>([])
  useEffect(() => {
    if (!publications.length) return
    read<{
      matches: { id: string; home_team: string; away_team: string; league: string; fixture_publication: string }[]
    }>('v6/daily/matches')
      .then((body) => {
        const rows: PredictionRecord[] = []
        for (const p of publications) {
          const fixture = body.matches.find((m) => m.id === p.match_id && m.fixture_publication === 'AVAILABLE')
          if (!fixture) continue
          for (const [key, market] of Object.entries(keys)) {
            const values = probabilities(p, key)
            if (!values) continue
            const prob = Math.max(...values)
            const index = values.indexOf(prob)
            rows.push({
              id: [p.match_id, p.model, key].join('/'),
              model: p.model,
              match: fixture.home_team + ' – ' + fixture.away_team,
              league: fixture.league,
              prob,
              market,
              pick: (key === '1x2' ? ['1', 'X', '2'] : key === 'btts' ? ['Yok', 'Var'] : ['Alt', 'Üst'])[index],
              date: new Date(p.kickoff).toLocaleDateString('tr-TR', { timeZone: 'Europe/Istanbul' }),
              publishedAt: new Date(p.created_at).toLocaleString('tr-TR', { timeZone: 'Europe/Istanbul' }),
              result: '—',
              hash: p.data_sha256.slice(0, 8) + '…',
              status: p.evaluated_markets.includes(market) ? 'degerlendirildi' : 'bekliyor',
            })
          }
        }
        set(rows)
      })
      .catch(() => set([]))
  }, [publications])
  return records
}
