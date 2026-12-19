// Only public display data. Never persist live scores, quotes or the prediction ledger.
const prefix = 'ma:v105:analysis:'
const lifetime = 6 * 60 * 60 * 1000

export function analysisKey(match: {
  id: string; iso: string; kickoff: number; leagueKey: string
  home: { name: string }; away: { name: string }
}, view: string) {
  return prefix + JSON.stringify([match.id, match.iso, match.kickoff, match.leagueKey,
    match.home.name, match.away.name, view])
}

export function loadAnalysis<T>(key: string, valid: (value: T) => boolean): T | undefined {
  try {
    const raw = localStorage.getItem(key)
    if (!raw) return
    const { expires, value } = JSON.parse(raw)
    if (Number.isFinite(expires) && expires > Date.now() && valid(value)) return value
    localStorage.removeItem(key)
  } catch { /* Storage may be blocked or corrupt. Fetch the original instead. */ }
}

export function saveAnalysis(key: string, kickoff: number, value: unknown) {
  const now = Date.now()
  if (!Number.isFinite(kickoff) || kickoff <= now) return
  try {
    const keys = Object.keys(localStorage).filter(k => k.startsWith(prefix))
    if (keys.length >= 80 && !keys.includes(key)) {
      let oldest = keys[0], first = Infinity
      for (const k of keys) {
        let expires = 0
        try { expires = JSON.parse(localStorage.getItem(k) || '{}').expires || 0 } catch {}
        if (expires < first) { oldest = k; first = expires }
      }
      localStorage.removeItem(oldest)
    }
    localStorage.setItem(key, JSON.stringify({expires: Math.min(now + lifetime, kickoff), value}))
  } catch { /* A full store must not interrupt analysis. */ }
}
