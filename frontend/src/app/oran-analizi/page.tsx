'use client'
import { reportFor, useFeed, type Report } from '@/lib/data'
import { useState, useEffect } from 'react'
import Link from 'next/link'
import { ArrowLeft, ArrowRight, RefreshCw } from 'lucide-react'
import { Brand } from '@/components/shell/brand'
import { ThemeToggle } from '@/components/shell/theme-toggle'
import { PageHeader } from '@/components/ds/panel'
import { StatusPill } from '@/components/ds/status'

type Card = NonNullable<Report['analysis']>['cards'][number]
const fmt = (x: number, digits = 2) => x.toLocaleString('tr-TR', {
  minimumFractionDigits: digits, maximumFractionDigits: digits,
})
const percent = (p: number) => '%' + fmt(100 * p, 1)
function probability(p: unknown): p is number {
  return typeof p === 'number' && Number.isFinite(p) && p >= 0 && p <= 1
}
function parseOdds(value: string): number | null {
  if (!/^\d+(?:[.,]\d+)?$/.test(value.trim())) return null
  const n = Number(value.trim().replace(',', '.'))
  return Number.isFinite(n) && n > 1 ? n : null
}
const categories = [
  { id: 'all', label: 'Tümü' },
  { id: 'goals', label: 'Gol ve maç sonucu' },
  { id: 'corners', label: 'Korner' },
  { id: 'cards', label: 'Kart' },
]
function category(c: Card) {
  return c.key.includes('corners') ? 'corners' : c.key.includes('cards') ? 'cards' : 'goals'
}

function Market({ card, inputs, setInput, manual }: {
  card: Card; inputs: string[]; setInput: (i: number, value: string) => void; manual: boolean
}) {
  // "Diğer" is an aggregate, not a quoted exact-score outcome.
  const comparable = card.key !== 'scores'
  const values = card.labels.map((_, i) => card.values?.[i])
  const coherent = values.every(probability) &&
    Math.abs(values.reduce<number>((a, v) => a + (v ?? 0), 0) - 1) < 1e-6
  const odds = card.labels.map((_, i) => parseOdds(inputs[i] ?? ''))
  const sum = manual && comparable && odds.every((o) => o !== null)
    ? odds.reduce<number>((a, o) => a + 1 / (o ?? 1), 0) : null
  return (
    <article className="overflow-hidden rounded-xl border bg-card">
      <div className="flex flex-wrap items-start justify-between gap-2 border-b px-4 py-3">
        <div>
          <h2 className="text-sm font-semibold">{card.title}</h2>
          <p className="mt-1 text-xs text-muted-foreground">{card.model} · Örnek (ev / dep): {card.samples.join(' / ')}</p>
        </div>
        <StatusPill tone="neutral">{coherent ? 'Deneysel model' : 'Veri yetersiz'}</StatusPill>
      </div>
      <div className="overflow-x-auto">
        <table className="w-full text-sm">
          <thead><tr className="border-b text-left text-xs text-muted-foreground">
            <th className="px-4 py-3">Sonuç</th><th className="px-3 py-3">Model %</th>
            <th className="px-3 py-3">Teorik oran</th>
            {manual && comparable && <><th className="px-3 py-3">Girilen oran</th><th className="px-3 py-3">Marjsız piyasa %</th><th className="px-3 py-3">Fark (yp)</th></>}
          </tr></thead>
          <tbody>{card.labels.map((label, i) => {
            const raw = values[i]
            const p = coherent && probability(raw) ? raw : null
            const o = odds[i]
            const q = sum !== null && o !== null ? (1/o)/sum : null
            const difference = p !== null && q !== null ? (p-q)*100 : null
            return <tr key={i} className="border-b last:border-b-0">
              <td className="px-4 py-3 font-medium">{label}</td>
              <td className="px-3 py-3 tabular-nums">{p === null ? '—' : percent(p)}</td>
              <td className="px-3 py-3 font-mono">{p !== null && p > 0 && Number.isFinite(1/p) ? fmt(1/p) : '—'}</td>
              {manual && comparable && <>
                <td className="px-3 py-3"><input aria-label={card.title + ' ' + label + ' oranı'} inputMode="decimal"
                  value={inputs[i] ?? ''} onChange={e => setInput(i, e.target.value)}
                  aria-invalid={!!inputs[i] && o === null}
                  placeholder="—" className="w-24 rounded-md border bg-background px-2 py-1.5 font-mono" /></td>
                <td className="px-3 py-3 tabular-nums">{q === null ? '—' : percent(q)}</td>
                <td className="px-3 py-3 tabular-nums">{difference === null ? '—' : (difference > 0 ? '+' : '') + fmt(difference, 1)}</td>
              </>}
            </tr>
          })}</tbody>
        </table>
      </div>
      {manual && comparable && <p className="border-t px-4 py-2 text-xs text-muted-foreground">
        {sum === null ? 'Marj hesabı için aynı kaynağın tüm sonuç oranlarını (1’den büyük) gir.' :
          'Girilen oranların toplam örtük olasılığı: ' + percent(sum) + ' · Marj: ' + fmt((sum-1)*100, 1) + ' yp.'}
      </p>}
      {manual && !comparable && <p className="border-t px-4 py-2 text-xs text-muted-foreground">Skor pazarı: Diğer sonuçlar birleştirildiği için piyasa marjı karşılaştırılmaz.</p>}
    </article>
  )
}

export default function OddsPage() {
  const { today, tomorrow, loaded, failed } = useFeed(true)
  const [day, setDay] = useState('all')
  const [league, setLeague] = useState('all')
  const [id, select] = useState('')
  const [group, setGroup] = useState('all')
  const [manual, setManual] = useState(false)
  const [quotes, setQuotes] = useState<Record<string, string[]>>({})
  const [report, setReport] = useState<Report>()
  const [error, setError] = useState(false)
  const [attempt, retry] = useState(0)
  const matches = [...today, ...tomorrow].filter(m => m.status === 'yaklasan' && Number.isFinite(m.kickoff))
  const leagues = [...new Set(matches.map(m => m.league))].sort()
  const filtered = matches.filter(m => (day === 'all' || m.day === day) && (league === 'all' || m.league === league))
  const match = filtered.find(m => m.id === id) ?? filtered[0]
  useEffect(() => {
    setQuotes({})
    setManual(false)
    setReport(undefined)
    setError(false)
    if (!match) return
    let active = true
    reportFor(match).then(r => { if (active) setReport(r) })
      .catch(() => { if (active) setError(true) })
    return () => { active = false }
  }, [match?.id, attempt])
  const analysis = report?.id === match?.id ? report?.analysis : undefined
  const cards = analysis?.cards ?? []
  const shown = cards.filter(c => group === 'all' || category(c) === group)
  const available = cards.filter(c => c.values?.length === c.labels.length && c.values.every(probability) &&
    Math.abs(c.values.reduce((a,b) => a+b,0)-1) < 1e-6).length
  const inputClass = 'min-w-0 rounded-lg border bg-card p-2 text-sm'
  return (
    <div className="flex min-h-dvh flex-col">
      <header className="border-b bg-background/85 backdrop-blur">
        <div className="mx-auto flex h-16 w-full max-w-[1440px] items-center justify-between gap-3 px-4 md:px-6 lg:px-8">
          <Brand /><div className="flex items-center gap-2">
            <Link href="/" className="inline-flex items-center gap-1.5 rounded-lg border px-3 py-1.5 text-xs font-medium"><ArrowLeft className="size-3.5" aria-hidden="true"/>Ana sayfa</Link>
            <ThemeToggle />
          </div>
        </div>
      </header>
      <main className="page-stagger mx-auto w-full max-w-[1440px] flex-1 space-y-5 px-4 py-5 md:px-6 lg:px-8">
        <PageHeader eyebrow="Oran Analizi · Deneysel" title="Model ve piyasa karşılaştırması"
          description="Marjsız teorik oranlar, kaynak ve örnek kapsamı. Model olasılığı gerçek sonuç garantisi değildir."
          aside={<StatusPill tone="neutral">Salt okunur</StatusPill>}/>
        <section className="grid gap-3 sm:grid-cols-3">
          {[
            ['Pazar kapsamı', available + ' / ' + cards.length],
            ['Model sürümü', analysis?.model_version ?? '—'],
            ['Otomatik piyasa verisi', 'Mevcut değil'],
          ].map(([label, value]) => <div key={label} className="rounded-xl border bg-card p-4">
            <p className="text-xs text-muted-foreground">{label}</p><p className="mt-2 break-words text-lg font-semibold">{value}</p>
          </div>)}
        </section>
        <section className="space-y-4 rounded-xl border bg-card p-4">
          <div className="grid gap-3 md:grid-cols-[1fr_1fr_2fr]">
            <label className="flex min-w-0 flex-col gap-1 text-xs text-muted-foreground">Gün
              <select className={inputClass} value={day} onChange={e=>setDay(e.target.value)}><option value="all">Bugün ve yarın</option><option value="bugun">Bugün</option><option value="yarin">Yarın</option></select>
            </label>
            <label className="flex min-w-0 flex-col gap-1 text-xs text-muted-foreground">Lig
              <select className={inputClass} value={league} onChange={e=>setLeague(e.target.value)}><option value="all">Tüm ligler</option>{leagues.map(l=><option key={l}>{l}</option>)}</select>
            </label>
            <label className="flex min-w-0 flex-col gap-1 text-xs text-muted-foreground">Maç
              <select className={inputClass} value={match?.id ?? ''} onChange={e=>select(e.target.value)}>
                {!match && <option value="">Maç yok</option>}
                {filtered.map(m=><option key={m.id} value={m.id}>{m.date} · {m.time} · {m.home.name} – {m.away.name}</option>)}
              </select>
            </label>
          </div>
          {match && <div className="flex flex-wrap items-center justify-between gap-2">
            <div><p className="font-semibold">{match.home.name} – {match.away.name}</p><p className="text-xs text-muted-foreground">{match.league} · {match.date} {match.time}</p></div>
            <Link href={'/mac-analisti?mac='+encodeURIComponent(match.id)} className="inline-flex items-center gap-2 rounded-lg border px-3 py-2 text-xs">Maç analizi <ArrowRight className="size-3.5"/></Link>
          </div>}
          <div className="flex flex-wrap gap-2">
            {categories.map(c=><button key={c.id} onClick={()=>setGroup(c.id)} aria-pressed={group===c.id}
              className={'rounded-lg border px-3 py-2 text-xs font-medium '+(group===c.id?'bg-primary text-primary-foreground':'bg-card')}>{c.label}</button>)}
          </div>
          <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={manual} onChange={e=>{setManual(e.target.checked);if(!e.target.checked)setQuotes({})}}/> Elle girilen oranları karşılaştır</label>
          <p className="text-xs text-muted-foreground">Piyasa sağlayıcısı bağlı değil. Elle girilen oranlar doğrulanmaz, kaydedilmez ve otomatik piyasa verisi sayılmaz. Karşılaştırma yalnızca aynı kaynağın aynı zamandaki eşdeğer pazarları için anlamlıdır.</p>
          {manual && <button className="rounded-lg border px-3 py-1.5 text-xs" onClick={()=>setQuotes({})}>Girilen oranları temizle</button>}
        </section>
        {error ? <div role="alert" className="rounded-xl border bg-card p-4">Analiz alınamadı. <button className="ml-2 inline-flex items-center gap-1 underline" onClick={()=>retry(n=>n+1)}><RefreshCw className="size-3"/>Tekrar dene</button></div>
          : failed && !match ? <p role="alert">Maç bülteni alınamadı.</p>
          : !loaded || (match && report?.id !== match.id) ? <p role="status">Yükleniyor…</p>
          : !shown.length ? <p className="rounded-xl border bg-card p-4 text-sm">{!match ? 'Filtreye uygun yaklaşan maç bulunamadı.' : 'Bu seçim için doğrulanmış maç öncesi model verisi yok.'}</p>
          : <div className="grid gap-4 xl:grid-cols-2">{shown.map(c=><Market key={c.key} card={c} manual={manual} inputs={quotes[c.key] ?? []} setInput={(i,value)=>setQuotes(prev=>{const next=[...(prev[c.key]??[])];next[i]=value;return {...prev,[c.key]:next}})}/>)}</div>}
        {analysis && <p className="break-words text-xs text-muted-foreground">Model kaydı: {analysis.created_at || '—'} · Arşiv: {analysis.original_manifest ?? '—'}</p>}
      </main>
    </div>
  )
}
