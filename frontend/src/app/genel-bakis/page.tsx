'use client'
import { HistoryCoverage } from '@/components/landing/history-coverage'
import {useRecords} from '@/lib/v0-predictions'
import Link from 'next/link'
import { ArrowRight } from 'lucide-react'
import { useFeed, useArchiveTable } from '@/lib/data'
import { PageHeader, Panel, PanelHeader } from '@/components/ds/panel'
import { StatCard, StatGrid, StatusPill } from '@/components/ds/status'
import { MatchCard } from '@/components/match/match-parts'
import { RecordStatus } from '@/components/performance/record-status'
import { ServiceStatus } from '@/components/system/service-status'

export default function OverviewPage() {
  const RECORDS=useRecords()
  const {today,loaded,date,updated,leagues:LEAGUES,services:SERVICES}=useFeed(true)
  const {coverage}=useArchiveTable()
  const featured = today.slice(0,6)
  const eligible = today.filter(m=>m.eligibility==='uygun').length
  return (
    <div className="flex flex-col gap-5">
      <PageHeader
        eyebrow={`Genel Bakış · ${date}`}
        title={today.length?'Günlük bülten':'Günlük bülten bekleniyor'}
        description="Bugünün fikstürü, kod tabanlı istatistiksel yorumlar ve model çıktıları tek ekranda. Deneysel tahminler maçtan önce kaydedilir."
        aside={
          <>
            <StatusPill tone="positive">Bülten {updated}</StatusPill>
            <Link
              href="/mac-merkezi"
              className="inline-flex items-center gap-1.5 rounded-lg bg-primary px-3 py-1.5 text-xs font-semibold text-primary-foreground hover:bg-primary/90"
            >
              Maç Merkezi
              <ArrowRight className="size-3.5" aria-hidden="true" />
            </Link>
          </>
        }
      />

      <HistoryCoverage />
      <StatGrid cols={5}>
        <StatCard label="Bugünkü maç" value={loaded?String(today.length):"—"} hint={new Set(today.map(m=>m.league)).size+" lig"} />
        <StatCard label="Analize uygun" value={eligible?String(eligible):"—"} hint="Veri bekleniyor" />
        <StatCard label="Son 30 gün isabet" value="—" hint="Veri bekleniyor" />
        <StatCard label="Ortalama Brier" value="—" hint="Veri bekleniyor" />
        <StatCard label="Arşiv kapsamı" value={coverage} hint="Skor, korner ve kart alanları" />
      </StatGrid>

      <section aria-labelledby="featured-title" className="flex flex-col gap-3">
        <div className="flex items-end justify-between gap-3">
          <div>
            <h2 id="featured-title" className="text-sm font-semibold">
              Bugünün öne çıkan maçları
            </h2>
            <p className="text-xs text-muted-foreground">Günlük bültendeki maçlar, başlama saatine göre.</p>
          </div>
          <Link href="/mac-merkezi" className="shrink-0 text-xs font-medium text-primary hover:underline">
            Tümünü gör
          </Link>
        </div>
        <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
          {featured.map((m) => (
            <MatchCard key={m.id} match={m} />
          ))}
        </div>
      </section>

      <div className="grid gap-5 xl:grid-cols-3">
        <Panel className="xl:col-span-2" aria-labelledby="league-title">
          <PanelHeader id="league-title" title="Lig özeti" description="Bugünkü maç sayısı ve sezon ortalamaları" />
          <div className="scroll-thin overflow-x-auto">
            <table className="w-full min-w-[560px] text-sm">
              <thead>
                <tr className="border-b text-left text-[11px] uppercase tracking-wider text-muted-foreground">
                  <th scope="col" className="px-4 py-2.5 font-medium md:px-5">Lig</th>
                  <th scope="col" className="px-3 py-2.5 text-right font-medium">Bugün</th>
                  <th scope="col" className="px-3 py-2.5 text-right font-medium">Uygun</th>
                  <th scope="col" className="px-3 py-2.5 text-right font-medium">Ort. gol</th>
                  <th scope="col" className="px-3 py-2.5 text-right font-medium">Ort. korner</th>
                  <th scope="col" className="px-4 py-2.5 text-right font-medium md:px-5">Durum</th>
                </tr>
              </thead>
              <tbody>
                {LEAGUES.map((l) => (
                  <tr key={l.name} className="border-b last:border-0 hover:bg-muted/30">
                    <td className="px-4 py-2.5 md:px-5">
                      <div className="flex items-center gap-2.5">
                        <span className="grid h-5 w-7 place-items-center rounded border bg-muted font-mono text-[9px] font-semibold">{l.code}</span>
                        <span className="font-medium">{l.name}</span>
                        <span className="hidden text-xs text-muted-foreground sm:inline">{l.country}</span>
                      </div>
                    </td>
                    <td className="tabular px-3 py-2.5 text-right font-mono">{l.today}</td>
                    <td className="tabular px-3 py-2.5 text-right font-mono text-muted-foreground">{l.eligible}</td>
                    <td className="tabular px-3 py-2.5 text-right font-mono">{l.avgGoals??'—'}</td>
                    <td className="tabular px-3 py-2.5 text-right font-mono">{l.avgCorners??'—'}</td>
                    <td className="px-4 py-2.5 text-right md:px-5">
                      <StatusPill tone={l.status === 'Aktif' ? 'positive' : 'warning'}>{l.status}</StatusPill>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Panel>

        <Panel aria-labelledby="sys-title">
          <PanelHeader
            id="sys-title"
            title="Sistem"
            description="Servis sağlığı"
            action={
              <Link href="/sistem" className="text-xs font-medium text-primary hover:underline">
                Detay
              </Link>
            }
          />
          <ul className="flex flex-col">
            {SERVICES.map((s) => (
              <li key={s.name} className="flex items-center justify-between gap-3 border-b px-4 py-2.5 last:border-0 md:px-5">
                <span className="text-sm">{s.name}</span>
                <ServiceStatus status={s.status} />
              </li>
            ))}
          </ul>
        </Panel>
      </div>

      <Panel aria-labelledby="rec-title">
        <PanelHeader
          id="rec-title"
          title="Son tahmin kayıtları"
          description="Deneysel · Maç öncesinde kaydedilen tahminler"
          action={
            <Link href="/performans" className="text-xs font-medium text-primary hover:underline">
              Performans
            </Link>
          }
        />
        <ul className="grid md:grid-cols-2">
          {!RECORDS.length && Array.from({length:6},(_,i)=>(
            <li key={i} className="flex items-center gap-3 border-b px-4 py-3 md:px-5 md:odd:border-r">
              <div className="flex min-w-0 flex-1 flex-col gap-0.5 text-muted-foreground">
                <span className="text-sm font-medium">{i===0?'Doğrulanmış kayıt bekleniyor':'—'}</span>
                <span className="text-xs">— · — · —</span>
              </div>
              <span className="font-mono text-xs text-muted-foreground">—</span>
              <StatusPill tone="neutral" dot={false}>—</StatusPill>
            </li>
          ))}
          {RECORDS.slice(0, 6).map((r) => (
            <li key={r.id} className="flex items-center gap-3 border-b px-4 py-3 md:px-5 md:odd:border-r">
              <div className="flex min-w-0 flex-1 flex-col gap-0.5">
                <span className="truncate text-sm font-medium">{r.match}</span>
                <span className="text-xs text-muted-foreground">
                  {r.market} · {r.pick} · <span className="tabular font-mono">%{r.prob}</span>
                </span>
              </div>
              <span className="tabular hidden font-mono text-xs text-muted-foreground sm:inline">{r.result}</span>
              <RecordStatus status={r.status} />
            </li>
          ))}
        </ul>
      </Panel>
    </div>
  )
}
