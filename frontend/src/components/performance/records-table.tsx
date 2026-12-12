'use client'
import {useRecords} from '@/lib/v0-predictions'

import { useState } from 'react'
import { type PredictionRecord } from '@/lib/data'
import { Panel, PanelHeader } from '@/components/ds/panel'
import { Segmented } from '@/components/ds/segmented'
import { EmptyState } from '@/components/ds/states'
import { RecordStatus } from './record-status'

type Filter = 'tumu' | PredictionRecord['status']

export function RecordsTable({ days, league }: { days: number; league: string }) {
  const RECORDS=useRecords(days, league)
  const [filter, setFilter] = useState<Filter>('tumu')
  const rows = RECORDS.filter((r) => filter === 'tumu' || r.status === filter)

  return (
    <Panel aria-labelledby="records-title">
      <PanelHeader
        id="records-title"
        title="Tahmin kayıtları"
        description="Deneysel tahminler maçtan önce kaydedilir. Tek kaynaklı sonuçlar isabete katılmaz."
        action={
          <Segmented
            label="Sonuç filtresi"
            size="sm"
            value={filter}
            onChange={setFilter}
            options={[
              { value: 'tumu', label: 'Tümü' },
              { value: 'kazandi', label: 'Doğru' },
              { value: 'kaybetti', label: 'Yanlış' },
              { value: 'bekliyor', label: 'Bekliyor' },
            ]}
          />
        }
      />
      <>
          <div className="scroll-thin hidden overflow-x-auto md:block">
            <table className="w-full min-w-[860px] text-sm">
              <thead>
                <tr className="border-b text-left text-[11px] uppercase tracking-wider text-muted-foreground">
                  <th scope="col" className="px-5 py-2.5 font-medium">Tarih</th>
                  <th scope="col" className="px-3 py-2.5 font-medium">Maç</th>
                  <th scope="col" className="px-3 py-2.5 font-medium">Market</th>
                  <th scope="col" className="px-3 py-2.5 text-right font-medium">Olasılık</th>
                  <th scope="col" className="px-3 py-2.5 font-medium">Sonuç</th>
                  <th scope="col" className="px-3 py-2.5 font-medium">Durum</th>
                  <th scope="col" className="px-5 py-2.5 font-medium">SHA-256</th>
                </tr>
              </thead>
              <tbody>
                {!rows.length && <tr><td colSpan={7} className="h-[456px]">
                  <EmptyState title="Kayıt yok" description="Bu filtre için doğrulanmış tahmin kaydı bekleniyor." />
                </td></tr>}
                {rows.map((r) => (
                  <tr key={r.id} className="border-b last:border-0 hover:bg-muted/30">
                    <td className="tabular px-5 py-2.5 font-mono text-xs text-muted-foreground">{r.date}</td>
                    <td className="px-3 py-2.5">
                      <div className="flex flex-col">
                        <span className="font-medium">{r.match}</span>
                        <span className="text-[11px] text-muted-foreground">{r.league}</span>
                      </div>
                    </td>
                    <td className="px-3 py-2.5">
                      <div className="flex flex-col">
                        <span>
                          {r.market} · {r.pick}
                        </span>
                        <span className="text-[11px] text-muted-foreground">{r.model}</span>
                      </div>
                    </td>
                    <td className="tabular px-3 py-2.5 text-right font-mono">%{r.prob}</td>
                    <td className="tabular px-3 py-2.5 font-mono text-xs">{r.result}</td>
                    <td className="px-3 py-2.5">
                      <RecordStatus status={r.status} />
                    </td>
                    <td className="px-5 py-2.5">
                      <div className="flex flex-col">
                        <span className="font-mono text-[11px]">{r.hash}</span>
                        <span className="text-[11px] text-muted-foreground">{r.publishedAt}</span>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <ul className="flex flex-col md:hidden">
            {!rows.length && <li><EmptyState title="Kayıt yok" description="Doğrulanmış tahmin kaydı bekleniyor." /></li>}
            {rows.map((r) => (
              <li key={r.id} className="flex flex-col gap-2 border-b px-4 py-3 last:border-0">
                <div className="flex items-start justify-between gap-2">
                  <span className="text-sm font-medium">{r.match}</span>
                  <RecordStatus status={r.status} />
                </div>
                <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-muted-foreground">
                  <span>
                    {r.market} · {r.pick}
                  </span>
                  <span className="tabular font-mono text-foreground">%{r.prob}</span>
                  <span className="tabular font-mono">{r.result}</span>
                  <span className="font-mono">{r.hash}</span>
                </div>
              </li>
            ))}
          </ul>
      </>
    </Panel>
  )
}
