'use client'
import { reportFor, useFeed, type Report } from '@/lib/data'
import { useState, useEffect } from 'react'
import Link from 'next/link'
import { ArrowLeft, ArrowRight, GitCompareArrows, Percent, TrendingUp } from 'lucide-react'
import { Brand } from '@/components/shell/brand'
import { ThemeToggle } from '@/components/shell/theme-toggle'
import { PageHeader } from '@/components/ds/panel'
import { StatusPill } from '@/components/ds/status'



const FEATURES = [
  { icon: GitCompareArrows, title: 'Model olasılığı', body: 'Seçilen maçın deneysel maç öncesi analizinden alınır.' },
  { icon: TrendingUp, title: 'Teorik model oranı', body: 'Ondalık oran, 1 / olasılık formülüyle marjsız hesaplanır.' },
  { icon: Percent, title: 'Bahis şirketi oranı', body: 'Piyasa verisi mevcut değil' },
]

export default function OddsPage() {
  const {today, tomorrow, loaded, failed} = useFeed(true)
  const matches = [...today, ...tomorrow]
  const [id, select] = useState('')
  const match = matches.find(m => m.id === id) ?? matches[0]
  const [report, setReport] = useState<Report>()
  const [error, setError] = useState(false)
  useEffect(() => {
    if (!match) return
    let active = true
    setError(false)
    reportFor(match).then(r => { if (active) setReport(r) })
      .catch(() => { if (active) setError(true) })
    return () => {active = false}
  }, [match?.id])
  const cards = report && report.id === match?.id ? report.analysis?.cards : undefined
  const fmt = (x: number) => x.toLocaleString('tr-TR', {minimumFractionDigits: 2, maximumFractionDigits: 2})
  const rows = cards?.flatMap(c => c.labels.map((label,i) => ({
    market: c.title, label, p: c.values?.[i]
  })))
  return (
    <div className="flex min-h-dvh flex-col">
      <header className="border-b bg-background/85 backdrop-blur">
        <div className="mx-auto flex h-16 w-full max-w-[1440px] items-center justify-between gap-3 px-4 md:px-6 lg:px-8">
          <Brand />
          <div className="flex items-center gap-2">
            <Link
              href="/"
              className="inline-flex items-center gap-1.5 rounded-lg border px-3 py-1.5 text-xs font-medium text-muted-foreground transition-colors hover:text-foreground"
            >
              <ArrowLeft className="size-3.5" aria-hidden="true" />
              Ana sayfa
            </Link>
            <ThemeToggle />
          </div>
        </div>
      </header>

      <main className="page-stagger mx-auto w-full max-w-[1440px] flex-1 px-4 py-5 md:px-6 lg:px-8 lg:py-6">
        <div className="flex flex-col gap-5">
          <PageHeader
            eyebrow="Oran Analizi · Deneysel"
            title="Teorik model oranları"
            description="Bu değerler model olasılıklarından hesaplanır. Bahis şirketi fiyatı içermez."
            aside={<StatusPill tone="neutral">Model verisi</StatusPill>}
          />

          <div className="grid gap-3 md:grid-cols-3">
            {FEATURES.map((f) => (
              <article key={f.title} className="flex flex-col gap-3 rounded-xl border bg-card p-4">
                <span className="grid size-9 place-items-center rounded-lg border bg-accent text-primary">
                  <f.icon className="size-4" aria-hidden="true" />
                </span>
                <div className="flex flex-col gap-1">
                  <h2 className="text-sm font-semibold">{f.title}</h2>
                  <p className="text-sm leading-relaxed text-muted-foreground">{f.body}</p>
                </div>
              </article>
            ))}
          </div>

          <section className="overflow-hidden rounded-xl border bg-card">
            <div className="flex flex-col gap-2 border-b px-5 py-4 sm:flex-row sm:items-center sm:justify-between">
              <div className="flex flex-col">
                <select aria-label="Maç" className="w-full max-w-full rounded-lg border bg-card p-2 text-sm" value={match?.id ?? ''} onChange={e=>select(e.target.value)}>
                  {matches.map(m => <option key={m.id} value={m.id}>{m.date} · {m.home.name} – {m.away.name}</option>)}
                </select>
              </div>
              <StatusPill tone="neutral">{cards?.length ?? 0} pazar</StatusPill>
            </div>
            <div className="overflow-x-auto">
              <table className="w-full text-sm">
                <thead><tr className="border-b text-left text-xs text-muted-foreground">
                  {['Pazar', 'Sonuç', 'Olasılık', 'Teorik oran', 'Piyasa'].map(h=><th className="px-3 py-3" key={h}>{h}</th>)}
                </tr></thead>
                <tbody>
                  {rows?.map(({market,label,p}) => <tr key={market+label} className="border-b last:border-b-0">
                    <td className="px-3 py-3">{market}</td><td className="px-3">{label}</td>
                    <td className="px-3 tabular-nums">{p == null ? '—' : '%'+fmt(p*100)}</td>
                    <td className="px-3 font-mono">{p && p > 0 ? fmt(1/p) : '—'}</td>
                    <td className="px-3 text-muted-foreground">—</td>
                  </tr>)}
                  {!rows?.length && <tr><td colSpan={5} className="p-4">{failed || error ? 'Analiz alınamadı' :
                    !loaded || (match && report?.id !== match.id) ? 'Yükleniyor…' : 'Maç öncesi veri yetersiz'}</td></tr>}
                </tbody>
              </table>
            </div>
          </section>

          <div className="flex flex-col gap-3 rounded-xl border bg-card px-5 py-4 sm:flex-row sm:items-center sm:justify-between">
            <p className="text-sm text-muted-foreground">
              Piyasa verisi mevcut değil
            </p>
            <Link
              href={match ? "/mac-analisti?mac="+match.id : "/mac-merkezi"}
              className="inline-flex w-fit shrink-0 items-center gap-1.5 rounded-lg bg-primary px-3 py-1.5 text-xs font-semibold text-primary-foreground hover:bg-primary/90"
            >
              Maç Analizlerine geç
              <ArrowRight className="size-3.5" aria-hidden="true" />
            </Link>
          </div>
        </div>
      </main>
    </div>
  )
}
