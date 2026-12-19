'use client'

import { useState } from 'react'
import { Segmented, SelectField } from '@/components/ds/segmented'
import {useTracking} from '@/lib/tracking'
import {TrackingSummary} from '@/components/tracking-summary'
import {leagueNames,usePerformance} from '@/lib/v0-predictions'
import { PageHeader, Panel, PanelHeader } from '@/components/ds/panel'
import { Meter } from '@/components/ds/football'
import { StatCard, StatGrid, StatusPill } from '@/components/ds/status'
import { RecordsTable } from '@/components/performance/records-table'



export default function PerformancePage() {
  const [days, setDays] = useState('7')
  const [league, setLeague] = useState('Tümü')
  const { scores, leagues, primary } = usePerformance(Number(days), league)
  const tracking=useTracking()
  const options=[...new Set([...leagues,...Object.keys(tracking?.periods?.['90']?.leagues??{}).map(k=>leagueNames[k]??k)])]
  const show = (n?: number) => n == null ? '—' : n.toLocaleString('tr-TR')
  return (
    <div className="flex flex-col gap-5">
      <PageHeader
        eyebrow="Tahmin Performansı"
        title="Ana tahmin performansı"
        description="Günlük oran, tutan ana tahmin sayısının sonuçlanan maç sayısına bölünmesiyle hesaplanır."
        aside={<>
          <SelectField label="Lig" options={options} value={league} onChange={setLeague} />
          <Segmented label="Dönem" size="sm" value={days} onChange={setDays}
            options={['7','30','90'].map(value => ({value, label: value + ' gün'}))} />
        </>}
      />

      <TrackingSummary tracking={tracking} days={days} league={Object.keys(leagueNames).find(k=>leagueNames[k]===league)??league}/>
      <h2 className="font-semibold">İki kaynakla doğrulanan tahminler · Son {days} gün</h2>
      <StatGrid cols={5}>
        <StatCard label="İsabet" value={primary?.accuracy == null ? '—' : '%' + primary.accuracy.toLocaleString('tr-TR', { maximumFractionDigits: 2 })} hint="Tutan / sonuçlanan" />
        <StatCard label="Sonuçlanan" value={show(primary?.measured)} hint="Tekil maç" />
        <StatCard label="Tutan" value={show(primary?.correct)} hint="Doğrulandı" />
        <StatCard label="Tutmayan" value={show(primary?.incorrect)} hint="Doğrulandı" />
        <StatCard label="Bekleyen" value={show(primary?.pending)} hint="Sonuç veya doğrulama" />
      </StatGrid>
      <p className="text-sm text-muted-foreground" role="status">
        {primary ? <>Ana seçimi kaydedilmemiş {show(primary.legacy)} maç ve değerlendirme dışı {show(primary.excluded)} maç var.
          {!primary.measured && ' Bu dönemde doğrulanmış ana tahmin sonucu henüz yok.'}</> :
          'İki kaynakla doğrulanmış dönem verisi henüz yok.'}
      </p>


      <Panel aria-labelledby="perf-title">
        <PanelHeader id="perf-title" title="Market bazlı performans" description="Bu ayrıntılı tabloda aynı maç birden fazla pazarda yer alabilir. Satırlar genel isabete eklenmez." />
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
              {!scores.length && <tr><td colSpan={7} className="p-5">Pazar kaydı yok.</td></tr>}
              {scores.map((p) => (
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
