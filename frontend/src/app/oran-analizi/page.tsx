'use client'
import { oddsRows, useFeed } from '@/lib/data'
import type { Metadata } from 'next'
import Link from 'next/link'
import { ArrowLeft, ArrowRight, GitCompareArrows, Percent, TrendingUp } from 'lucide-react'
import { Brand } from '@/components/shell/brand'
import { ThemeToggle } from '@/components/shell/theme-toggle'
import { PageHeader } from '@/components/ds/panel'
import { StatusPill } from '@/components/ds/status'



const FEATURES = [
  {
    icon: GitCompareArrows,
    title: 'Model ve piyasa karşılaştırması',
    body: 'Her market için piyasa oranından türetilen olasılık ile model olasılığı yan yana; fark güven aralığıyla birlikte.',
  },
  {
    icon: TrendingUp,
    title: 'Oran hareketi takibi',
    body: 'Açılıştan maç başlangıcına kadar olasılık değişimi zaman çizelgesinde. Ani hareketler ayrıca işaretlenir.',
  },
  {
    icon: Percent,
    title: 'Marj ve normalizasyon',
    body: 'Ham oranlardaki marj ayrıştırılır, olasılıklar normalize edilir. Hesaplama yöntemi her satırda görünür.',
  },
]

export default function OddsComingSoonPage() {
  const PREVIEW = oddsRows(useFeed().today,4)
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
            eyebrow="Oran Analizi · Geliştirme aşamasında"
            title="Piyasa ne düşünüyor, model ne diyor?"
            description="Oran Analizi, piyasa oranlarını olasılığa çevirip platformdaki model çıktılarıyla karşılaştıracak. Amaç yönlendirme değil, iki bağımsız tahmin kaynağını şeffaf biçimde yan yana koymak."
            aside={<StatusPill tone="warning">Yakında</StatusPill>}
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
                <h2 className="text-sm font-semibold">Önizleme</h2>
                <p className="text-xs text-muted-foreground">Piyasa ve model verileri bekleniyor</p>
              </div>
              <StatusPill tone="neutral">Yakında</StatusPill>
            </div>
            <div className="overflow-x-auto">
              <table className="w-full min-w-[560px] text-sm">
                <thead>
                  <tr className="border-b text-left text-[11px] tracking-wider text-muted-foreground uppercase">
                    <th className="px-5 py-2.5 font-medium">Maç</th>
                    <th className="px-5 py-2.5 font-medium">Market</th>
                    <th className="px-5 py-2.5 text-right font-medium">Piyasa</th>
                    <th className="px-5 py-2.5 text-right font-medium">Model</th>
                    <th className="px-5 py-2.5 text-right font-medium">Fark</th>
                  </tr>
                </thead>
                <tbody>
                  {PREVIEW.map((r,i) => {
                    const diff = r.model_p!=null && r.market_p!=null ? r.model_p-r.market_p : null
                    return (
                      <tr key={i} className="border-b last:border-b-0">
                        <td className="px-5 py-3 font-medium">{r.match}</td>
                        <td className="px-5 py-3 text-muted-foreground">{r.market}</td>
                        <td className="px-5 py-3 text-right font-mono tabular-nums text-muted-foreground">
                          {r.market_p ?? '—'}
                        </td>
                        <td className="px-5 py-3 text-right font-mono tabular-nums">{r.model_p ?? '—'}</td>
                        <td
                          className={`px-5 py-3 text-right font-mono tabular-nums ${diff!==null && diff > 0 ? 'text-primary' : 'text-warning'}`}
                        >
                          {diff==null?'—':diff>0?`+${diff}`:diff}
                        </td>
                      </tr>
                    )
                  })}
                </tbody>
              </table>
            </div>
          </section>

          <div className="flex flex-col gap-3 rounded-xl border bg-card px-5 py-4 sm:flex-row sm:items-center sm:justify-between">
            <p className="text-sm text-muted-foreground">
              Modül yayına girdiğinde Genel Bakış ekranında duyurulacak. O zamana kadar maç analizleri kullanımda.
            </p>
            <Link
              href="/genel-bakis"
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
