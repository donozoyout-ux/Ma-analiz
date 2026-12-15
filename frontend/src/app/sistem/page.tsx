'use client'

import { useState, useEffect } from 'react'
import { read, useFeed } from '@/lib/data'
import { PageHeader, Panel, PanelHeader } from '@/components/ds/panel'
import { StatCard, StatGrid, StatusPill } from '@/components/ds/status'
import { JobStatus, ServiceStatus } from '@/components/system/service-status'
const formatTime = (stamp?: string | null) => stamp ? new Date(stamp).toLocaleString('tr-TR', {
  timeZone: 'Europe/Istanbul', day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit',
}) : '—'


export default function SystemPage() {
  const {services:SERVICES}=useFeed()
  const [worker, set] = useState<{
    scheduler_active: boolean; last_check?: string; next_run?: string; error?: string
    running: boolean; login_trigger: boolean; quota?: { requests: number; blocked: boolean }
    quota_limit?: number; release_time?: string; release_count?: number; daily_rows?: number
    history?: {started: string; status: string; jobs: string[]; seconds: number; error?: string}[]
  }>()
  useEffect(() => {
    let active = true
    const refresh = () => read<NonNullable<typeof worker>>('v66/worker/status')
      .then(value => { if (active) set(value) }).catch(() => { if (active) set(undefined) })
    refresh()
    const timer = window.setInterval(refresh, 60000)
    return () => { active = false; window.clearInterval(timer) }
  }, [])
  const jobs: Record<string, string> = {
    bulletin: 'Günlük bülten', fixtures: 'Fikstür', prematch: 'Maç öncesi tahmin', results: 'Maç sonuçları',
    technical: 'Teknik veriler', review: 'Bekleyen sonuçlar', performance: 'Performans raporu',
  }
  const active = worker?.scheduler_active
  const quota = worker?.quota
  const issue = worker?.error || (quota?.blocked ? 'Kota engeli' : null)
  return (
    <div className="flex flex-col gap-5">
      <PageHeader
        eyebrow="Sistem · Operasyon Merkezi"
        title="Servisler ve veri hatları"
        description="Platformu besleyen servislerin sağlığı, zamanlanmış işlerin çıktıları ve uyarılar. Kullanıcı arayüzü salt okunur çalışır."
        aside={<StatusPill tone={active && !issue ? 'positive' : 'warning'}>
          {!worker ? 'Servis kontrolü' : worker.running ? 'Görev çalışıyor' : active == null ? 'Worker durumu bilinmiyor' : active ? 'Zamanlayıcı etkin' : 'Zamanlayıcı kapalı'}
        </StatusPill>}
      />

      <StatGrid cols={4}>
        <StatCard label="Son kontrol" value={formatTime(worker?.last_check)} hint="İstanbul saati" />
        <StatCard label="Sonraki kontrol" value={formatTime(worker?.next_run)} hint={active ? 'Her 5 dakikada bir' : 'Windows Görev Zamanlayıcı'} />
        <StatCard label="API kotası" value={quota?.requests != null ? quota.requests + ' / ' + worker?.quota_limit : '—'} hint="Son kayıt · UTC günü" />
        <StatCard label="Hata durumu" value={!worker ? '—' : issue ? 'Hata' : 'Hata yok'} hint={issue ?? 'Son görev kontrolü'} />
      </StatGrid>
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
        <StatCard label="Son imzalı günlük kayıt" value={formatTime(worker?.release_time)} hint="İstanbul saati · indeks zamanı" />
        <StatCard label="R2 günlük maç kaydı" value={String(worker?.daily_rows ?? '—')} hint={(worker?.release_count ?? '—') + ' imzalı günlük paket'} />
      </div>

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

      <Panel aria-labelledby="jobs-title">
        <PanelHeader id="jobs-title" title="Görev geçmişi" description="Son 12 kontrol · İstanbul saati" />
        <ul className="flex flex-col">
          {!worker?.history?.length && <li className="p-4 text-sm text-muted-foreground">Görev geçmişi bekleniyor.</li>}
          {worker?.history?.map(j => (
            <li key={j.started} className="flex items-center gap-3 border-b px-4 py-2.5 last:border-0 md:px-5">
              <span className="tabular shrink-0 font-mono text-xs text-muted-foreground">{formatTime(j.started)}</span>
              <div className="flex min-w-0 flex-1 flex-col">
                <span className="text-xs">{j.jobs.map(id => jobs[id.split('/').at(-1) ?? ''] ?? id).join(' · ') || 'Görev kontrolü'}</span>
                <span className="text-[11px] text-muted-foreground">
                  {j.seconds} sn · {j.error || (j.status === 'NOOP' ? 'Bekleyen iş yok' : 'Yerel çalışma')}
                </span>
              </div>
              <JobStatus status={j.status === 'ERROR' ? 'basarisiz' : 'basarili'} />
            </li>
          ))}
        </ul>
      </Panel>
    </div>
  )
}
