'use client'

import { useState, useEffect } from 'react'
import { read, useFeed } from '@/lib/data'
import { PageHeader, Panel, PanelHeader } from '@/components/ds/panel'
import { StatCard, StatGrid, StatusPill } from '@/components/ds/status'
import { JobStatus, ServiceStatus } from '@/components/system/service-status'
import { StateShowcase } from '@/components/system/state-showcase'


export default function SystemPage() {
  const {services:SERVICES}=useFeed()
  const [worker, set] = useState<{
    scheduler_active: boolean; last_run: string | null; recent_jobs: string[]
    cold_start: {get: number; list: number; put: number; bytes: number}
  }>()
  useEffect(() => {
    read<NonNullable<typeof worker>>('v66/worker/status').then(set).catch(() => set(undefined))
  }, [])
  const usage = worker?.cold_start
  const JOBS = [
    ['00:05', 'Günlük bülten'], ['08:00', 'Fikstür güncellemesi'],
    ['Maç', 'Maç öncesi analiz'], ['MS', 'Skor ve teknik veriler'],
    ['Gece', 'Gece yarısını geçen maçlar'], ['23:55', 'Performans raporu'],
  ].map(([time, name]) => ({
    name, time, detail: 'İstanbul saati', duration: 'Otomasyon kapalı',
    status: 'bilinmiyor' as const,
  }))
  return (
    <div className="flex flex-col gap-5">
      <PageHeader
        eyebrow="Sistem · Operasyon Merkezi"
        title="Servisler ve veri hatları"
        description="Platformu besleyen servislerin sağlığı, zamanlanmış işlerin çıktıları ve uyarılar. Kullanıcı arayüzü salt okunur çalışır."
        aside={<StatusPill tone="warning">{worker ? 'Zamanlayıcı kapalı' : 'Servis kontrolü'}</StatusPill>}
      />

      <StatGrid cols={4}>
        <StatCard label="Sağlıklı servis" value={SERVICES.filter(s=>s.status==="saglikli").length+" / "+SERVICES.length} hint="Son sağlık kontrolü" />
        <StatCard label="R2 ilk okuma" value={usage ? String(usage.get) + ' GET' : '—'} hint={usage ? usage.list + ' LIST · ' + usage.put + ' PUT' : 'Veri bekleniyor'} />
        <StatCard label="Günlük paket" value={usage ? usage.bytes.toLocaleString('tr-TR') : '—'} hint="Bayt"  />
        <StatCard label="Son çalışma" value={worker?.last_run ? new Date(worker.last_run).toLocaleTimeString('tr-TR', { timeZone: 'Europe/Istanbul' }) : '—'} hint="İstanbul saati"  />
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
          <PanelHeader id="jobs-title" title="Zamanlanmış işler" description="İstanbul saatine göre planlanan işler" />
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
