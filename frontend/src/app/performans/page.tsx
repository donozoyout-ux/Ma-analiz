'use client'

import {usePerformance} from '@/lib/v0-predictions'
import { PERF_MARKETS as emptyMarkets } from '@/lib/data'
import { PageHeader, Panel, PanelHeader } from '@/components/ds/panel'
import { Meter } from '@/components/ds/football'
import { StatCard, StatGrid, StatusPill } from '@/components/ds/status'
import { RecordsTable } from '@/components/performance/records-table'



export default function PerformancePage() {
  const scores=usePerformance(90)
  const PERF_MARKETS=scores.length?scores:emptyMarkets
  return (
    <div className="flex flex-col gap-5">
      <PageHeader
        eyebrow="Tahmin Performansı"
        title="Şeffaf, denetlenebilir sonuçlar"
        description="Doğru ve yanlış tahminler birlikte yayınlanır. İsabetin yanında Brier ve log loss ile olasılıkların ne kadar iyi kalibre edildiği ölçülür."
        aside={<StatusPill tone="neutral" dot={false}>Son 90 gün</StatusPill>}
      />

      <StatGrid cols={5}>
        <StatCard label="Toplam kayıt" value="—" hint="Veri bekleniyor" />
        <StatCard label="Genel isabet" value="—" hint="Veri bekleniyor" />
        <StatCard label="Ortalama Brier" value="—" hint="Veri bekleniyor" />
        <StatCard label="Ortalama log loss" value="—" hint="Veri bekleniyor" />
        <StatCard label="Bekleyen" value="—" hint="Veri bekleniyor" />
      </StatGrid>

      <Panel aria-labelledby="perf-title">
        <PanelHeader id="perf-title" title="Market bazlı performans" description="İsabet çubuğu, %50 temel oranına göre okunmalıdır" />
        <div className="scroll-thin overflow-x-auto">
          <table className="w-full min-w-[760px] text-sm">
            <thead>
              <tr className="border-b text-left text-[11px] uppercase tracking-wider text-muted-foreground">
                <th scope="col" className="px-4 py-2.5 font-medium md:px-5">Market</th>
                <th scope="col" className="px-3 py-2.5 font-medium">Model</th>
                <th scope="col" className="px-3 py-2.5 text-right font-medium">Kayıt</th>
                <th scope="col" className="w-56 px-3 py-2.5 font-medium">İsabet</th>
                <th scope="col" className="px-3 py-2.5 text-right font-medium">Brier</th>
                <th scope="col" className="px-3 py-2.5 text-right font-medium">Log loss</th>
                <th scope="col" className="px-4 py-2.5 text-right font-medium md:px-5">Durum</th>
              </tr>
            </thead>
            <tbody>
              {PERF_MARKETS.map((p) => (
                <tr key={p.market+p.model} className="border-b last:border-0 hover:bg-muted/30">
                  <td className="px-4 py-3 font-medium md:px-5">{p.market}</td>
                  <td className="px-3 py-3 text-muted-foreground">{p.model}</td>
                  <td className="tabular px-3 py-3 text-right font-mono">{p.records}</td>
                  <td className="px-3 py-3">
                    <div className="flex items-center gap-3">
                      <Meter value={p.accuracy} label={`${p.market} isabet`} />
                      <span className="tabular w-12 shrink-0 text-right font-mono text-xs">{p.accuracy==null?'—':'%'+p.accuracy.toFixed(1)}</span>
                    </div>
                  </td>
                  <td className="tabular px-3 py-3 text-right font-mono">{p.brier?.toFixed(3)??'—'}</td>
                  <td className="tabular px-3 py-3 text-right font-mono">{p.logloss?.toFixed(3)??'—'}</td>
                  <td className="px-4 py-3 text-right md:px-5">
                    <StatusPill tone={"neutral"}>{p.status}</StatusPill>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Panel>

      <RecordsTable />
    </div>
  )
}
