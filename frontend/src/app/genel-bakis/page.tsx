'use client'
import { CalendarRows, homeLeagues, isHomeLeague, useHomeCalendar } from '@/components/landing/home-calendar'
import { useEffect, useState } from 'react'
import { HistoryCoverage } from '@/components/landing/history-coverage'
import {useRecords} from '@/lib/v0-predictions'
import Link from 'next/link'
import { ArrowRight } from 'lucide-react'
import { isCupLeague } from '@/lib/daily-analysis-link'
import { useFeed, useArchiveTable } from '@/lib/data'
import { PageHeader, Panel, PanelHeader } from '@/components/ds/panel'
import { StatCard, StatGrid, StatusPill } from '@/components/ds/status'
import { MatchCard } from '@/components/match/match-parts'
import { RecordStatus } from '@/components/performance/record-status'
import { ServiceStatus } from '@/components/system/service-status'

export default function OverviewPage() {
  const RECORDS=useRecords()
  const {today,tomorrow,tomorrowLoaded,tomorrowFailed,loaded,failed,date,updated,parts,archive,leagueCoverage,leagues:LEAGUES,services:SERVICES}=useFeed(true)
  const {coverage}=useArchiveTable()
  const [leagueFilter, setLeagueFilter] = useState('all')
  const calendar=useHomeCalendar()
  useEffect(()=>{
    const key=new URLSearchParams(window.location.search).get('lig')
    if(key&&isHomeLeague(key))setLeagueFilter(key)
  },[])
  function selectLeague(key:string){
    setLeagueFilter(key)
    const url=new URL(location.href)
    if(isHomeLeague(key))url.searchParams.set('lig',key)
    else url.searchParams.delete('lig')
    history.replaceState(history.state,'',url)
  }
  const LEAGUE_LIST=[...LEAGUES,...[['nl.1','Eredivisie','Hollanda'],['en.2','Championship','İngiltere']].map(([key,name,country])=>({
    key,name,country,code:key.slice(0,2).toUpperCase(),today:'—',eligible:'—',avgGoals:null,avgCorners:null,status:'Bekleniyor'
  }))]
  const extra=(key:string)=>today.some(m=>m.leagueKey===key)?[]:(calendar?.leagues[key]??[]).filter(r=>r.day===calendar?.day)
  const counts = new Map<string, number>()
  for (const p of parts) {
    if (Number.isSafeInteger(p.counts.regulation) && p.counts.regulation > 0) {
      counts.set(p.league, (counts.get(p.league) ?? 0) + p.counts.regulation)
    }
  }
  const keys = new Set([...LEAGUE_LIST.map(l=>l.key), ...counts.keys(), ...today.map(m=>m.leagueKey)])
  const archiveLeagues = [...keys].map(key => ({
    archived: counts.get(key) ?? null,
    key,
    name: LEAGUE_LIST.find(l => l.key === key)?.name ?? today.find(m=>m.leagueKey===key)?.league ?? key,
    country: LEAGUE_LIST.find(l => l.key === key)?.country,
    today: today.filter(m => m.leagueKey === key).length + extra(key).length,
  })).sort((a,b) => b.today-a.today || a.name.localeCompare(b.name,'tr'))
  const activeFilter = keys.has(leagueFilter) ? leagueFilter : 'all'
  const cupFilter = isCupLeague(activeFilter)
  const featured = activeFilter === 'all' ? today : today.filter(m => m.leagueKey === activeFilter)
  const nextCups = tomorrow.filter(m => isCupLeague(m.leagueKey) && (activeFilter === 'all' || m.leagueKey === activeFilter))
  const selectedHome=isHomeLeague(activeFilter)
  const additional=Object.keys(homeLeagues).filter(k=>activeFilter==='all'||k===activeFilter).flatMap(k=>extra(k).map(row=>({key:k,row})))
    .sort((a,b)=>(a.row.time??'Z').localeCompare(b.row.time??'Z'))
  const upcoming=(calendar?.leagues[activeFilter]??[]).filter(r=>r.day!==calendar?.day)
  function fixtureLabel(key:string, n:number) {
    const state=leagueCoverage[0]?.[key]
    if(isHomeLeague(key)){
      if(n)return n+' maç bültende'
      if(!calendar)return 'Takvim yükleniyor…'
      const rows=calendar.leagues[key]
      if(!rows)return 'Takvim alınamadı'
      if(extra(key).length)return extra(key).length+' maç bugün · fikstür'
      return rows.length?rows.length+' maç · 7 gün':'7 gün içinde kayıt yok'
    }
    if(failed)return 'Bülten alınamadı'
    if(isCupLeague(key) && !n && tomorrow.some(m=>m.leagueKey===key))return tomorrow.filter(m=>m.leagueKey===key).length+' maç yarın'
    if(!loaded)return 'Bülten bekleniyor'
    if(state==='SOURCE_BLOCKED')return 'Fikstür kaynağı kapalı'
    if(state==='PARTIAL')return n+' kayıt · kapsam eksik'
    if(n)return n+' maç bültende'
    if(state==='SOURCE_UNAVAILABLE')return 'Fikstür alınamadı'
    if(state==='SCHEDULE_CONFLICT')return 'Fikstür uyuşmazlığı'
    return 'Fikstür doğrulanmadı'
  }
  const allExtra=Object.keys(homeLeagues).flatMap(k=>extra(k).map(()=>k))
  const eligible = today.filter(m=>m.eligibility==='uygun').length
  return (
    <div className="flex flex-col gap-5">
      <PageHeader
        eyebrow={`Genel Bakış · ${date}`}
        title={today.length||allExtra.length?'Günlük bülten':'Günlük bülten bekleniyor'}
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
        <StatCard label="Bültendeki maç" value={loaded||allExtra.length?String(today.length+allExtra.length):"—"} hint={new Set([...today.map(m=>m.leagueKey),...allExtra]).size+" lig"} />
        <StatCard label="Analize uygun" value={eligible?String(eligible):"—"} hint="Veri bekleniyor" />
        <StatCard label="Son 30 gün isabet" value="—" hint="Veri bekleniyor" />
        <StatCard label="Ortalama Brier" value="—" hint="Veri bekleniyor" />
        <StatCard label="Arşiv kapsamı" value={coverage} hint="Skor, korner ve kart alanları" />
      </StatGrid>

      <section aria-labelledby="bulletin-leagues-title" className="flex flex-col gap-3">
        <div className="flex items-end justify-between gap-2">
          <div>
            <h2 id="bulletin-leagues-title" className="text-sm font-semibold">Ligler ve günlük bülten</h2>
            <p className="text-xs text-muted-foreground">Arşiv kaydı ile günlük fikstür kapsamı ayrı gösterilir.</p>
          </div>
          <button type="button" aria-pressed={activeFilter === 'all'} onClick={() => selectLeague('all')}
            className="shrink-0 rounded-lg border px-3 py-2 text-xs font-medium aria-pressed:border-primary aria-pressed:text-primary">Tüm maçlar</button>
        </div>
        {archiveLeagues.length ? <div className="grid grid-cols-2 gap-2 sm:grid-cols-3 lg:grid-cols-4 xl:grid-cols-5">
          {archiveLeagues.map(l => <button type="button" key={l.key} data-league-filter={l.key}
            aria-pressed={activeFilter === l.key} onClick={() => selectLeague(l.key)}
            className="flex min-w-0 flex-col gap-1.5 rounded-xl border bg-card p-3 text-left hover:border-primary/60 focus-visible:outline-primary aria-pressed:border-primary aria-pressed:bg-primary/10">
            <span className="break-words text-sm font-semibold">{l.name}</span>
            <span className="text-[11px] text-muted-foreground">{l.country || 'Arşiv'} · {l.archived===null?'Temel arşiv kaydı doğrulanmadı':l.archived.toLocaleString('tr-TR')+' kayıt'}</span>
            <span className={'text-xs font-medium '+(loaded && l.today ? 'text-primary' : 'text-muted-foreground')}>{fixtureLabel(l.key,l.today-extra(l.key).length)}</span>
          </button>)}
        </div> : <p className="rounded-xl border p-3 text-xs text-muted-foreground">{archive ? 'Doğrulanmış lig kaydı bulunamadı.' : 'Temel arşiv kapsamı bekleniyor.'}</p>}
      </section>

      <section aria-labelledby="featured-title" className="flex flex-col gap-3">
        <div className="flex items-end justify-between gap-3">
          <div>
            <h2 id="featured-title" className="text-sm font-semibold">
              {activeFilter === 'all' ? 'Bugünkü tüm bülten maçları' : archiveLeagues.find(l => l.key === activeFilter)?.name + ' · Bugünkü maçlar'}
            </h2>
            <p className="text-xs text-muted-foreground">Analizli maçlar ve liglere göre ek fikstürler · Türkiye saati</p>
          </div>
          <Link href="/mac-merkezi" className="shrink-0 text-xs font-medium text-primary hover:underline">
            Tümünü gör
          </Link>
        </div>
        <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
          {loaded && !featured.length && !additional.length && !selectedHome && <p className="col-span-full rounded-xl border p-4 text-sm text-muted-foreground">{activeFilter==='all'?'Bugünkü bülten kaydı doğrulanmadı.':fixtureLabel(activeFilter,0)+'. Bu durum maç olmadığı anlamına gelmez.'}</p>}
          {featured.map((m) => (
            <MatchCard key={m.id} match={m} />
          ))}
        </div>
        {Array.from(new Set(additional.map(a=>a.key))).map(key=><CalendarRows key={key} league={key} rows={extra(key)} today={calendar!.day}/>)}
        {selectedHome&&!featured.length&&!additional.length&&<p role="status" className="rounded-xl border p-3 text-sm text-muted-foreground">
          {!calendar?'Takvim yükleniyor…':!calendar.leagues[activeFilter]?'Fikstür kaynağına ulaşılamadı.':'Bugün için takvimde kayıt yok.'}
        </p>}
        {selectedHome&&upcoming.length>0&&<>
          <h3 className="text-sm font-semibold">Önümüzdeki 6 gün · {homeLeagues[activeFilter]}</h3>
          <CalendarRows league={activeFilter} rows={upcoming} today={calendar!.day}/>
        </>}
        {(selectedHome||additional.length>0)&&<p className="text-xs text-muted-foreground">Takvim saatleri değişebilir. Yalnızca fikstür olarak gösterilen maçlar analiz ve kupon hesaplarına girmez.</p>}
      </section>

      {(activeFilter === 'all' || cupFilter) && <section aria-labelledby="next-cups-title" className="flex flex-col gap-3">
        <div className="flex items-end justify-between gap-3">
          <div>
            <h2 id="next-cups-title" className="text-sm font-semibold">Yarın · {cupFilter ? archiveLeagues.find(l=>l.key===activeFilter)?.name : 'UEFA maçları'}</h2>
            <p className="text-xs text-muted-foreground">Konferans, Avrupa ve Şampiyonlar Ligi. Analiz bağlantısı doğrulanmış maç kimliğini kullanır.</p>
          </div>
          <Link href="/mac-merkezi" className="shrink-0 text-xs font-medium text-primary hover:underline">Maç merkezi</Link>
        </div>
        {nextCups.length ? <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
          {nextCups.map(m=><MatchCard key={m.id} match={m}/>)}
        </div> : <p className="rounded-xl border p-4 text-sm text-muted-foreground" role="status">
          {tomorrowFailed ? 'Yarının UEFA fikstürü okunamadı.' : !tomorrowLoaded ? 'Yarının fikstürü yükleniyor…' : 'Yarın için doğrulanmış UEFA fikstürü bulunamadı; bu, maç olmadığı anlamına gelmez.'}
        </p>}
      </section>}
      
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
                {LEAGUE_LIST.map((l) => (
                  <tr key={l.name} className="border-b last:border-0 hover:bg-muted/30">
                    <td className="px-4 py-2.5 md:px-5">
                      <div className="flex items-center gap-2.5">
                        <span className="grid h-5 w-7 place-items-center rounded border bg-muted font-mono text-[9px] font-semibold">{l.code}</span>
                        <span className="font-medium">{l.name}</span>
                        <span className="hidden text-xs text-muted-foreground sm:inline">{l.country}</span>
                      </div>
                    </td>
                    <td className="tabular px-3 py-2.5 text-right font-mono">{extra(l.key).length||l.today}</td>
                    <td className="tabular px-3 py-2.5 text-right font-mono text-muted-foreground">{l.eligible}</td>
                    <td className="tabular px-3 py-2.5 text-right font-mono">{l.avgGoals??'—'}</td>
                    <td className="tabular px-3 py-2.5 text-right font-mono">{l.avgCorners??'—'}</td>
                    <td className="px-4 py-2.5 text-right md:px-5">
                      <StatusPill tone={l.status === 'Aktif' ? 'positive' : 'warning'}>{extra(l.key).length?'Fikstür':l.status}</StatusPill>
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
