'use client'

import { useState } from 'react'
import { Segmented, SelectField } from '@/components/ds/segmented'
import {usePerformance} from '@/lib/v0-predictions'
import { PERF_MARKETS as emptyMarkets } from '@/lib/data'
import { PageHeader, Panel, PanelHeader } from '@/components/ds/panel'
import { Meter } from '@/components/ds/football'
import { StatCard, StatGrid, StatusPill } from '@/components/ds/status'
import { RecordsTable } from '@/components/performance/records-table'



export default function PerformancePage() {
  const [days, setDays] = useState('90')
  const [league, setLeague] = useState('Tümü')
  const { scores, leagues } = usePerformance(Number(days), league)
  const total = scores.reduce((n, s) => n + s.total, 0)
  const pending = scores.reduce((n, s) => n + s.pending, 0)
  const count = (key: 'correct' | 'incorrect' | 'insufficient' | 'provisional_total' | 'provisional_correct') =>
    scores.reduce((n, s) => n + (s[key] ?? 0), 0)
  const provisional = count('provisional_total')
  const measured = scores.reduce((n, s) => n + s.matches, 0)
  const mean = (field: 'accuracy' | 'brier' | 'logloss') => measured
    ? (scores.reduce((n, s) => n + (s[field] ?? 0) * s.matches, 0) / measured).toFixed(field === 'accuracy' ? 1 : 3)
    : '—'
  const PERF_MARKETS=scores.length?scores:emptyMarkets
  return (
    <div className="flex flex-col gap-5">
      <PageHeader
        eyebrow="Tahmin Performansı"
        title="Şeffaf, denetlenebilir sonuçlar"
        description="Deneysel tahminlerin yalnızca iki kaynaktan doğrulanan sonuçları isabet, Brier ve log loss hesabına girer."
        aside={<>
          <SelectField label="Lig" options={leagues} value={league} onChange={setLeague} />
          <Segmented label="Dönem" size="sm" value={days} onChange={setDays}
            options={['7','30','90'].map(value => ({value, label: value + ' gün'}))} />
        </>}
      />

      <StatGrid cols={5}>
        <StatCard label="Toplam tahmin" value={scores.length ? String(total) : '—'} hint="Maç ve pazar" />
        <StatCard label="Kesin isabet" value={measured ? '%' + mean('accuracy') : '—'} hint="Doğrulanmış sonuçlar" />
        <StatCard label="Ortalama Brier" value={mean('brier')} hint="Doğrulanmış sonuçlar" />
        <StatCard label="Ortalama log loss" value={mean('logloss')} hint="Doğrulanmış sonuçlar" />
        <StatCard label="Bekleyen" value={scores.length ? String(pending) : '—'} hint="Sonuç veya doğrulama" />
      </StatGrid>

      <StatGrid cols={4}>
        <StatCard label="Tutan" value={scores.length ? String(count('correct')) : '—'} hint="Kesin" />
        <StatCard label="Tutmayan" value={scores.length ? String(count('incorrect')) : '—'} hint="Kesin" />
        <StatCard label="Yetersiz veri" value={scores.length ? String(count('insufficient')) : '—'} hint="Hesap dışı" />
        <StatCard label="Geçici isabet" value={provisional ? '%' + (100 * count('provisional_correct') / provisional).toFixed(1) : '—'}
          hint={provisional ? count('provisional_correct') + ' / ' + provisional + ' · Bekleyen, tek kaynak' : 'Tek kaynak bekleniyor'} />
      </StatGrid>

      <Panel aria-labelledby="perf-title">
        <PanelHeader id="perf-title" title="Market bazlı performans" description="Her maç ve pazar ayrı bir kayıttır. Eksik veriler değerlendirme dışında kalır." />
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

      <RecordsTable days={Number(days)} league={league} />
    </div>
  )
}
