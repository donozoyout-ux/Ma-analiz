'use client'

import { useBacktest } from '@/lib/v0-predictions'
import { MODELS, MODEL_SELECTION as defaults } from '@/lib/data'
import { PageHeader, Panel, PanelHeader } from '@/components/ds/panel'
import { Sparkline } from '@/components/ds/football'
import { StatCard, StatGrid, StatusPill, Tag } from '@/components/ds/status'




export default function ModelPage() {
  const test = useBacktest()
  const ece = test?.scores.test['1X2']?.ece
  const markets = ['1X2','OVER_2_5','BTTS','CORNERS_OVER_9.5','YELLOW_CARDS_OVER_3.5','RED_CARDS_OVER_0.5']
  const MODEL_SELECTION = defaults.map((row, i) => {
    const result = test?.scores.test[markets[i]]
    if (!result) return row
    return { ...row, primary: i < 3 ? 'Elo Poisson' : 'Negative Binomial',
      reason: result.matches + ' maç · Brier ' + (result.brier?.toFixed(3) ?? '—') +
        ' · Log loss ' + (result.log_loss?.toFixed(3) ?? '—') + ' · ECE ' + (result.ece?.toFixed(3) ?? '—') }
  })
  return (
    <div className="flex flex-col gap-5">
      <PageHeader
        eyebrow="Model ve Öğrenme"
        title="Hangi model, hangi market için, neden"
        description="Geçmiş maçlar tarih sırasıyla eğitim, doğrulama ve bağımsız teste ayrıldı. Bu deney canlı performanstan ayrıdır. Model ağırlıkları değişmedi."
        aside={<StatusPill tone="neutral">{test ? 'Deneysel geri test' : 'Kalibrasyon bekleniyor'}</StatusPill>}
      />

      <StatGrid cols={4}>
        <StatCard label="Aktif model" value={test ? 'V6.6' : '—'} hint="Deneysel"  />
        <StatCard label="Eğitim maçı" value={test?.counts.train.toLocaleString('tr-TR') ?? '—'} hint={test ? test.counts.validation + ' doğrulama maçı' : 'Veri bekleniyor'} />
        <StatCard label="Bağımsız test" value={String(test?.counts.test ?? '—')} hint="Ayrılan maç sayısı"  />
        <StatCard label="Kalibrasyon hatası" value={ece?.toFixed(3) ?? '—'} hint="1X2 · ECE"  />
      </StatGrid>

      <section aria-labelledby="models-title" className="flex flex-col gap-3">
        <h2 id="models-title" className="text-sm font-semibold">
          Model kütüphanesi
        </h2>
        <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
          {MODELS.map((m) => (
            <article key={m.name} className="flex flex-col gap-3 rounded-xl border bg-card/80 p-4">
              <div className="flex items-start justify-between gap-2">
                <div className="flex flex-col gap-0.5">
                  <h3 className="text-sm font-semibold">{m.name}</h3>
                  <p className="text-xs text-muted-foreground">{m.use}</p>
                </div>
                <StatusPill tone={"neutral"}>{test && ['Elo Poisson', 'Negative Binomial'].includes(m.name) ? 'Deneysel' : m.status}</StatusPill>
              </div>
              <p className="text-xs leading-relaxed text-muted-foreground">{m.desc}</p>
              <div className="rounded-lg border bg-background/40 px-3 py-2">
                <div className="flex items-center justify-between text-[11px] text-muted-foreground">
                  <span>Brier · son 6 ay</span>
                  <span className="tabular font-mono text-foreground">{m.brier.at(-1)?.toFixed(3)??'—'}</span>
                </div>
                <Sparkline values={m.brier.map((b) => -b)} />
              </div>
              <div className="mt-auto flex flex-wrap gap-1.5">
                {m.markets.map((mk) => (
                  <Tag key={mk}>{mk}</Tag>
                ))}
              </div>
            </article>
          ))}
        </div>
      </section>

      <Panel aria-labelledby="sel-title">
        <PanelHeader id="sel-title" title="Market bazlı model seçimi" description="Bağımsız testte yeterli verisi bulunan maçlar" />
        <div className="scroll-thin overflow-x-auto">
          <table className="w-full min-w-[640px] text-sm">
            <thead>
              <tr className="border-b text-left text-[11px] uppercase tracking-wider text-muted-foreground">
                <th scope="col" className="px-4 py-2.5 font-medium md:px-5">Market</th>
                <th scope="col" className="px-3 py-2.5 font-medium">Birincil</th>
                <th scope="col" className="px-3 py-2.5 font-medium">Yedek</th>
                <th scope="col" className="px-4 py-2.5 font-medium md:px-5">Geri test</th>
              </tr>
            </thead>
            <tbody>
              {MODEL_SELECTION.map((r) => (
                <tr key={r.market} className="border-b last:border-0 hover:bg-muted/30">
                  <td className="px-4 py-2.5 font-medium md:px-5">{r.market}</td>
                  <td className="px-3 py-2.5">
                    <span className="inline-flex items-center gap-1.5">
                      <span className="size-1.5 rounded-full bg-primary" aria-hidden="true" />
                      {r.primary}
                    </span>
                  </td>
                  <td className="px-3 py-2.5 text-muted-foreground">{r.fallback}</td>
                  <td className="px-4 py-2.5 text-xs text-muted-foreground md:px-5">{r.reason}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Panel>
    </div>
  )
}
