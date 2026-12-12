'use client'

import { JOBS, useFeed } from '@/lib/data'
import { PageHeader, Panel, PanelHeader } from '@/components/ds/panel'
import { StatCard, StatGrid, StatusPill } from '@/components/ds/status'
import { JobStatus, ServiceStatus } from '@/components/system/service-status'
import { StateShowcase } from '@/components/system/state-showcase'


export default function SystemPage() {
  const {services:SERVICES}=useFeed()
  return (
    <div className="flex flex-col gap-5">
      <PageHeader
        eyebrow="Sistem · Operasyon Merkezi"
        title="Servisler ve veri hatları"
        description="Platformu besleyen servislerin sağlığı, zamanlanmış işlerin çıktıları ve uyarılar. Kullanıcı arayüzü salt okunur çalışır."
        aside={<StatusPill tone="warning">Servis kontrolü</StatusPill>}
      />

      <StatGrid cols={4}>
        <StatCard label="Sağlıklı servis" value={SERVICES.filter(s=>s.status==="saglikli").length+" / "+SERVICES.length} hint="Son sağlık kontrolü" />
        <StatCard label="Ortalama uptime" value="—" hint="Veri bekleniyor" />
        <StatCard label="Bugünkü iş" value="—" hint="Veri bekleniyor" />
        <StatCard label="Son yayın" value="—" hint="Veri bekleniyor" />
      </StatGrid>

      <section aria-labelledby="svc-title" className="flex flex-col gap-3">
        <h2 id="svc-title" className="text-sm font-semibold">
          Servis sağlığı
        </h2>
        <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
          {SERVICES.map((s) => (
            <article key={s.name} className="flex flex-col gap-2 rounded-xl border bg-card/80 p-4">
              <div className="flex items-start justify-between gap-2">
                <h3 className="text-sm font-semibold">{s.name}</h3>
                <ServiceStatus status={s.status} />
              </div>
              <p className="text-xs leading-relaxed text-muted-foreground">{s.note}</p>
              <div className="mt-auto flex items-center justify-between border-t pt-2 font-mono text-[11px] text-muted-foreground">
                <span>kontrol {s.checked}</span>
                <span className="tabular">uptime {s.uptime}</span>
              </div>
            </article>
          ))}
        </div>
      </section>

      <div className="grid gap-5 xl:grid-cols-2">
        <Panel aria-labelledby="jobs-title">
          <PanelHeader id="jobs-title" title="Zamanlanmış işler" description="Bugün çalışan veri hattı adımları" />
          <ul className="flex flex-col">
            {JOBS.map((j) => (
              <li key={j.name} className="flex items-center gap-3 border-b px-4 py-2.5 last:border-0 md:px-5">
                <span className="tabular w-11 shrink-0 font-mono text-xs text-muted-foreground">{j.time}</span>
                <div className="flex min-w-0 flex-1 flex-col">
                  <span className="truncate font-mono text-xs">{j.name}</span>
                  <span className="truncate text-[11px] text-muted-foreground">
                    {j.detail} · {j.duration}
                  </span>
                </div>
                <JobStatus status={j.status} />
              </li>
            ))}
          </ul>
        </Panel>

        <StateShowcase />
      </div>
    </div>
  )
}
