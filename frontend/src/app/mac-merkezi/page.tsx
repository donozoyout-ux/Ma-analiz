'use client'
import {DailyLink} from '@/components/tracking-summary'
import { useState } from 'react'
import Link from 'next/link'
import { LineChart } from 'lucide-react'

import { PageHeader } from '@/components/ds/panel'
import { StatCard, StatGrid, StatusPill } from '@/components/ds/status'
import { useFeed } from '@/lib/data'
import { overviewPreview, useFixtureModels } from '@/lib/fixture-preview'
import { MatchCenter } from '@/components/match/match-center'

export default function MatchCenterPage() {
  const [week, loadWeek] = useState(false)
  const { matches, today, tomorrow, loaded, failed, weekTotal } = useFeed(true, week)
  const models = useFixtureModels()
  const live = today.filter((m) => m.status === 'canli').length
  const done = today.filter((m) => m.status === 'tamamlandi').length
  return (
    <div className="flex flex-col gap-5">
      <PageHeader
        eyebrow="Maç Merkezi"
        title="Fikstür ve model çıktıları"
        description="Deneysel olasılıklar maçtan önce kaydedilir. Durum ve skorlar son bülten anına aittir."
        aside={
          <>
            <Link href="/oran-analizi/maclar" className="inline-flex items-center gap-1.5 rounded-md border border-primary/40 px-3 py-1.5 text-xs font-medium text-primary hover:bg-primary/10"><LineChart className="size-3.5"/>Oran Takibi</Link>
            <StatusPill tone="positive">{failed ? 'Bağlantı hatası' : 'Günlük bülten'}</StatusPill>
            <StatusPill tone="neutral" dot={false}>
              Saatler TSİ
            </StatusPill>
          </>
        }
      />
      <DailyLink/>
      <StatGrid cols={4}>
        <StatCard
          label="Bugün"
          value={loaded ? String(today.length) : '—'}
          hint={`${live} canlı · ${done} tamamlandı`}
        />
        <StatCard label="Yarın" value={tomorrow.length ? String(tomorrow.length) : '—'} hint={tomorrow.length ? "Son bülten" : "Veri bekleniyor"} />
        <StatCard
          label="Bu hafta"
          value={weekTotal == null ? '—' : String(weekTotal)}
          hint={weekTotal == null ? 'Veri bekleniyor' : 'Önümüzdeki 7 gün'}
        />
        <StatCard
          label="Sınırlı / yetersiz veri"
          value={loaded ? String(today.filter((m) => m.eligibility !== 'uygun').length) : '—'}
          hint="Veri bekleniyor"
        />
      </StatGrid>
      <MatchCenter matches={matches.map(m => overviewPreview(m, models))} onWeek={() => loadWeek(true)} />
    </div>
  )
}
