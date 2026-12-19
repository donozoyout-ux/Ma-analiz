'use client'
import {DailyLink} from '@/components/tracking-summary'
import { CalendarRows, homeLeagues, isHomeLeague, useHomeCalendar } from '@/components/landing/home-calendar'
import { useEffect, useState } from 'react'
import {usePerformance} from '@/lib/v0-predictions'
import Link from 'next/link'
import { ArrowRight } from 'lucide-react'
import { isCupLeague } from '@/lib/daily-analysis-link'
import { useFeed } from '@/lib/data'
import { PageHeader } from '@/components/ds/panel'
import { StatCard, StatGrid, StatusPill } from '@/components/ds/status'
import { useFixtureModels, overviewPreview } from '@/lib/fixture-preview'
import { MatchCard } from '@/components/match/match-parts'

export default function OverviewPage() {
  const { primary } = usePerformance(30, 'Tümü')
  const {today:fixtures,tomorrow,tomorrowLoaded,tomorrowFailed,loaded,failed,date,updated,leagueCoverage,leagues:LEAGUES}=useFeed(true)
  const models=useFixtureModels()
  const today=fixtures.map(m=>overviewPreview(m,models))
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
  const LEAGUE_LIST=LEAGUES
  const extra=(key:string)=>today.some(m=>m.leagueKey===key)?[]:(calendar?.leagues[key]??[]).filter(r=>!r.id&&r.day===calendar?.day)
  const keys = new Set([...LEAGUE_LIST.map(l=>l.key), ...today.map(m=>m.leagueKey), ...Object.keys(homeLeagues)])
  const archiveLeagues = [...keys].map(key => ({
    key,
    name: LEAGUE_LIST.find(l => l.key === key)?.name ?? homeLeagues[key] ?? today.find(m=>m.leagueKey===key)?.league ?? key,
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
        description="Bugünün maçlarını incele veya seçili liglerin yedi günlük takvimine bak."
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

      <DailyLink/>
      <StatGrid cols={4}>
        <StatCard label="Bugünkü maçlar" value={loaded || allExtra.length ? String(today.length + allExtra.length) : '—'}
          hint={new Set([...today.map(m=>m.leagueKey),...allExtra]).size + ' lig'} />
        <StatCard label="Analize uygun" value={loaded ? String(eligible) : '—'} hint="Bugünkü bülten" />
        <StatCard label="Son 30 gün isabet" value={primary?.accuracy == null ? '—' : '%' + primary.accuracy.toLocaleString('tr-TR')}
          hint={primary?.measured ? primary.correct + ' / ' + primary.measured + ' ana tahmin' : 'Doğrulanmış sonuç bekleniyor'} />
        <StatCard label="Sonuç bekleyen" value={primary ? String(primary.pending) : '—'} hint="Son 30 gün · Ana tahmin" />
      </StatGrid>

      <section aria-label="Lig filtresi" className="flex flex-wrap items-center gap-2">
        {['all', ...Object.keys(homeLeagues)].map(key => {
          const count = today.filter(m => m.leagueKey === key).length
          const info = key === 'all' ? '' : fixtureLabel(key, count)
          return <button key={key} type="button" data-league-filter={key} title={info}
            aria-pressed={activeFilter === key} onClick={() => selectLeague(key)}
            className="min-h-10 rounded-full border px-3 text-xs font-semibold hover:border-primary/60 focus-visible:outline-primary aria-pressed:border-primary aria-pressed:bg-primary/10 aria-pressed:text-primary">
            {key === 'all' ? 'Tüm maçlar' : homeLeagues[key]}
            {key !== 'all' && <><span className="sr-only"> · {info}</span>
              {count + extra(key).length > 0 && <span aria-hidden className="ml-2 tabular-nums">{count + extra(key).length}</span>}</>}
          </button>
        })}
        <select aria-label="Diğer lig ve kupalar" value={selectedHome ? 'all' : activeFilter}
          className="min-h-10 max-w-full rounded-lg border bg-card px-3 text-sm md:ml-auto"
          onChange={e => selectLeague(e.target.value)}>
          <option value="all">Diğer lig ve kupalar</option>
          {archiveLeagues.filter(l => !isHomeLeague(l.key)).map(l =>
            <option key={l.key} value={l.key}>{l.name}{l.today > 0 ? ' · ' + l.today : ''}</option>)}
        </select>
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
            <MatchCard key={m.id} match={m} overview />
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
    </div>
  )
}
