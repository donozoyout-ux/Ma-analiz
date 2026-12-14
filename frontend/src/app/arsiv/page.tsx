'use client'

import { HistoricalScope } from '@/components/landing/historical-scope'
import { useArchiveTable } from '@/lib/data'
import { PageHeader, Panel, PanelHeader } from '@/components/ds/panel'
import { StatCard, StatGrid, StatusPill, Tag } from '@/components/ds/status'
import { cn } from '@/lib/utils'


function Coverage({ value }: { value: number }) {
  return (
    <span className="inline-flex items-center justify-end gap-2">
      <span className="hidden h-1 w-10 overflow-hidden rounded-full bg-muted sm:block" aria-hidden="true">
        <span
          className={cn('block h-full', value >= 95 ? 'bg-primary' : value >= 80 ? 'bg-warning' : 'bg-destructive')}
          style={{ width: `${value}%` }}
        />
      </span>
      <span className={cn('tabular w-9 font-mono text-xs', value < 80 && 'text-destructive', value >= 80 && value < 95 && 'text-warning')}>
        {value}%
      </span>
    </span>
  )
}

export default function ArchivePage() {
  const {ARCHIVE_ROWS,SOURCES,total,coverage}=useArchiveTable()
  return (
    <div className="flex flex-col gap-5">
      <PageHeader
        eyebrow="Veri Arşivi"
        title="Doğrulanmış, lisansı belli veri"
        description="Her alan kaynağı ve lisansıyla birlikte saklanır. Mükerrer ve tutarsız kayıtlar karantinaya alınır, analizde kullanılmaz."
        aside={<StatusPill tone={total?"positive":"neutral"}>{total?"SHA-256 doğrulandı":"Veri bekleniyor"}</StatusPill>}
      />

      <HistoricalScope />
      <StatGrid cols={4}>
        <StatCard label="Temel arşiv maçları" value={total?total.toLocaleString("tr-TR"):"—"} hint={ARCHIVE_ROWS.length+" lig-sezon"} />
        <StatCard label="Ortalama kapsam" value={coverage} hint="Skor, korner, kart" />
        <StatCard label="Karantina" value="—" hint="Veri bekleniyor" />
        <StatCard label="Mükerrer" value="—" hint="Veri bekleniyor" />
      </StatGrid>

      <section aria-labelledby="sources-title" className="flex flex-col gap-3">
        <h2 id="sources-title" className="text-sm font-semibold">
          Veri kaynakları ve lisanslar
        </h2>
        <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-4">
          {SOURCES.map((s) => (
            <article key={s.name} className="flex flex-col gap-2 rounded-xl border bg-card/80 p-4">
              <div className="flex items-start justify-between gap-2">
                <h3 className="text-sm font-semibold">{s.name}</h3>
                <span className="tabular font-mono text-[11px] text-muted-foreground">{s.lastSync}</span>
              </div>
              <p className="text-xs leading-relaxed text-muted-foreground">{s.scope}</p>
              <div className="mt-auto flex flex-wrap items-center gap-1.5 pt-1">
                <Tag>{s.license}</Tag>
                <StatusPill tone={s.tone}>{s.usage}</StatusPill>
              </div>
            </article>
          ))}
        </div>
      </section>

      <Panel aria-labelledby="cov-title">
        <PanelHeader id="cov-title" title="Temel teknik arşiv · lig ve sezon kapsamı" description="Alan bazında doldurulmuş kayıt oranı" />
        <div className="scroll-thin overflow-x-auto">
          <table className="w-full min-w-[820px] text-sm">
            <thead>
              <tr className="border-b text-left text-[11px] uppercase tracking-wider text-muted-foreground">
                <th scope="col" className="px-4 py-2.5 font-medium md:px-5">Lig</th>
                <th scope="col" className="px-3 py-2.5 font-medium">Sezon</th>
                <th scope="col" className="px-3 py-2.5 text-right font-medium">Maç</th>
                <th scope="col" className="px-3 py-2.5 text-right font-medium">Skor</th>
                <th scope="col" className="px-3 py-2.5 text-right font-medium">Korner</th>
                <th scope="col" className="px-3 py-2.5 text-right font-medium">Sarı</th>
                <th scope="col" className="px-3 py-2.5 text-right font-medium">Kırmızı</th>
                <th scope="col" className="px-3 py-2.5 text-right font-medium">İY korner</th>
                <th scope="col" className="px-4 py-2.5 font-medium md:px-5">Kaynak</th>
              </tr>
            </thead>
            <tbody>
              {!ARCHIVE_ROWS.length && <tr><td colSpan={9} className="p-5 text-muted-foreground">Arşiv verisi bekleniyor</td></tr>}
              {ARCHIVE_ROWS.map((r) => (
                <tr key={r.league + r.season} className="border-b last:border-0 hover:bg-muted/30">
                  <td className="px-4 py-2.5 font-medium md:px-5">{r.league}</td>
                  <td className="tabular px-3 py-2.5 font-mono text-xs text-muted-foreground">{r.season}</td>
                  <td className="tabular px-3 py-2.5 text-right font-mono">{r.matches}</td>
                  <td className="px-3 py-2.5 text-right"><Coverage value={r.score} /></td>
                  <td className="px-3 py-2.5 text-right"><Coverage value={r.corners} /></td>
                  <td className="px-3 py-2.5 text-right"><Coverage value={r.yellow} /></td>
                  <td className="px-3 py-2.5 text-right"><Coverage value={r.red} /></td>
                  <td className="px-3 py-2.5 text-right"><Coverage value={r.htCorners} /></td>
                  <td className="px-4 py-2.5 md:px-5">
                    <span className="inline-flex items-center gap-1.5">
                      <span className="text-xs">{r.source}</span>
                      <Tag>{r.license}</Tag>
                    </span>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Panel>
    </div>
  )
}
