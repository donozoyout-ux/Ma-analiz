type FixtureOdds = {
  status: string
  kickoff: number
  score?: unknown
  probs: { h: number; d: number; a: number } | null
  over25: number | null
  btts: number | null
}

export function singlePick(match: FixtureOdds, now = Date.now()) {
  if (match.status !== 'yaklasan' || match.score || !Number.isFinite(match.kickoff) || match.kickoff <= now) return null
  const choices: { label: string; percent: number }[] = []
  const valid = (n: unknown): n is number => typeof n === 'number' && Number.isFinite(n) && n >= 0 && n <= 100
  const p = match.probs
  if (p && [p.h, p.d, p.a].every(valid) && Math.abs(p.h + p.d + p.a - 100) <= 1) {
    choices.push({ label: 'Ev sahibi kazanır', percent: p.h },
      { label: 'Beraberlik', percent: p.d }, { label: 'Deplasman kazanır', percent: p.a })
  }
  function binary(value: number | null, yes: string, no: string) {
    if (valid(value)) choices.push({ label: yes, percent: value }, { label: no, percent: 100 - value })
  }
  binary(match.over25, '2,5 gol üst', '2,5 gol alt')
  binary(match.btts, 'Karşılıklı gol var', 'Karşılıklı gol yok')
  // Stable ties favour the first displayed market.
  return choices.sort((a, b) => b.percent - a.percent)[0] ?? null
}

export function calendarMarkets(probabilities?: Record<string, number[]>) {
  const ms = probabilities?.['1X2']
  let probs = null
  if (ms?.length === 3 && ms.every(n => Number.isFinite(n) && n >= 0 && n <= 1)) {
    const total = ms[0] + ms[1] + ms[2]
    if (Math.abs(total - 1) < 0.001) {
      const h = Math.round(ms[0] / total * 100)
      const d = Math.min(100 - h, Math.round(ms[1] / total * 100))
      probs = { h, d, a: 100 - h - d }
    }
  }
  function percent(values?: number[]) {
    if (values?.length !== 2 || !values.every(v => Number.isFinite(v) && v >= 0 && v <= 1) ||
        Math.abs(values[0] + values[1] - 1) >= 0.001) return null
    return Math.round(values[1] * 100)
  }
  return { probs, over25: percent(probabilities?.['OVER_2.5']), btts: percent(probabilities?.BTTS) }
}
