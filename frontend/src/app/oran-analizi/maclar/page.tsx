'use client'

import { useMemo, useState } from 'react'
import Link from 'next/link'
import { ArrowLeft, ChevronRight, Info, TrendingDown, CalendarDays } from 'lucide-react'
import { Brand } from '@/components/shell/brand'
import { ThemeToggle } from '@/components/shell/theme-toggle'
import { Panel, PanelHeader } from '@/components/ds/panel'
import { TeamBadge } from '@/components/ds/football'
import { dayKey, useFeed, type Match } from '@/lib/data'

const markets = [
  {id:'ms', label:'Maç Sonucu', columns:['1','X','2']},
  {id:'au25', label:'Alt / Üst 2,5', columns:['Alt','Üst']},
  {id:'kg', label:'Karşılıklı Gol', columns:['Var','Yok']},
] as const
type Market = typeof markets[number]['id']
const dayText = (iso:string) => new Date(iso+'T12:00:00Z').toLocaleDateString('tr-TR',{timeZone:'Europe/Istanbul',day:'numeric',month:'short',weekday:'short'})

function State({match}:{match:Match}) {
  const labels:Record<string,string> = {yaklasan:'Planlandı',canli:'Canlı',tamamlandi:'Bitti',ertelendi:'Ertelendi / iptal'}
  const label = labels[match.status] ?? 'Durum bekleniyor'
  return <div className="flex flex-col gap-1"><span className="font-mono text-xs tabular-nums">{match.time}</span>
    <span className={'text-[10px] '+(match.status==='canli'?'text-primary':'text-muted-foreground')}>{label}</span></div>
}
function EmptyQuote({selection}:{selection:string}) {
  return <div className="flex flex-col items-end gap-0.5 font-mono tabular-nums text-muted-foreground" aria-label={selection+': piyasa verisi yok'}>
    <span className="text-[11px]" title="Açılış kaydı yok">—</span>
    <span className="text-sm" title="Güncel / kapanış kaydı yok">—</span>
  </div>
}
function MatchTable({league,matches,market}:{league:string;matches:Match[];market:Market}) {
  const columns = markets.find(m=>m.id===market)!.columns
  return <section className="min-w-0 overflow-hidden rounded-lg border bg-card" aria-label={league}>
    <header className="flex items-center justify-between gap-2 border-b bg-surface px-4 py-2.5">
      <h2 className="flex items-center gap-2 text-xs font-semibold uppercase tracking-wider"><span className="size-1.5 rounded-full bg-primary"/>{league}</h2>
      <span className="font-mono text-[10px] text-muted-foreground">{matches.length} maç</span>
    </header>
    <div className="w-full min-w-0 max-w-full overflow-x-auto">
      <table className="block w-full min-w-0 text-sm md:table md:min-w-[570px]">
        <thead className="hidden md:table-header-group"><tr className="border-b text-[10px] uppercase tracking-wider text-muted-foreground">
          <th scope="col" className="w-20 px-3 py-2 text-left font-normal">Saat</th>
          <th scope="col" className="px-2 py-2 text-left font-normal">Maç</th>
          {columns.map(c=><th key={c} scope="col" className="w-24 px-3 py-2 text-right font-normal"><span className="block text-foreground">{c}</span><span className="block whitespace-nowrap normal-case tracking-normal">Açılış / Son</span></th>)}
          <th scope="col" className="px-3 py-2 text-right font-normal">Analiz</th>
        </tr></thead>
        <tbody className="block min-w-0 md:table-row-group">{matches.map(m=><tr key={m.id} data-fixture-id={m.id} className="grid min-w-0 grid-cols-6 gap-x-1 border-b last:border-0 hover:bg-muted/20 md:table-row">
          <td className="col-span-2 min-w-0 px-3 py-2 md:py-3"><State match={m}/></td>
          <th scope="row" className="col-span-4 min-w-0 px-2 py-2 text-left font-normal md:py-3">
            <div className="flex min-w-0 flex-col gap-1.5">
              {([m.home,m.away] as const).map((t,i)=><div key={i} className="flex items-center gap-2">
                <TeamBadge name={t.name} short={t.short} size="sm"/>
                <span className="min-w-0 flex-1 break-words text-xs font-medium">{t.name}</span>
                {Array.isArray(m.score)&&m.score.length===2&&m.score.every(x=>Number.isInteger(x)&&x>=0)&&<span className="font-mono text-xs font-semibold tabular-nums">{m.score[i]}</span>}
              </div>)}
            </div>
          </th>
          {columns.map(c=><td key={c} className="col-span-1 min-w-0 px-1 py-2 md:px-3 md:py-3"><span className="block text-right text-[10px] text-muted-foreground md:hidden">{c}</span><EmptyQuote selection={c}/></td>)}
          <td className="col-span-3 col-start-4 min-w-0 px-2 py-2 text-right md:px-3 md:py-3"><Link href={'/oran-analizi?mac='+encodeURIComponent(m.id)} className="inline-flex items-center gap-1 whitespace-nowrap rounded-md border border-primary/40 px-2 py-1.5 text-xs text-primary hover:bg-primary/10">Analiz <ChevronRight className="size-3"/><span className="sr-only">{m.home.name+' – '+m.away.name}</span></Link></td>
        </tr>)}</tbody>
      </table>
    </div>
  </section>
}
export default function OddsFixturesPage(){
  const {today,tomorrow,loaded,failed,tomorrowLoaded,tomorrowFailed}=useFeed(true)
  const [date,setDate]=useState('today'), [league,setLeague]=useState('all'), [market,setMarket]=useState<Market>('ms')
  const matches=date==='today'?today:tomorrow
  const dayLoaded=date==='today'?loaded:tomorrowLoaded, dayFailed=date==='today'?failed:tomorrowFailed
  const leagues=Array.from(new Set(matches.map(m=>m.league))).sort((a,b)=>a.localeCompare(b,'tr'))
  const selected=matches.filter(m=>league==='all'||m.league===league)
  const groups=useMemo(()=>{
    const result=new Map<string,Match[]>()
    for(const m of [...selected].sort((a,b)=>a.league.localeCompare(b.league,'tr')||(Number.isFinite(a.kickoff)?a.kickoff:Infinity)-(Number.isFinite(b.kickoff)?b.kickoff:Infinity)))result.set(m.league,[...(result.get(m.league)??[]),m])
    return [...result.entries()]
  },[selected])
  return <div className="flex min-h-dvh w-full min-w-0 flex-col">
    <header className="border-b bg-background/85 backdrop-blur">
      <div className="mx-auto flex min-h-16 w-full max-w-[1440px] flex-wrap items-center justify-between gap-2 px-4 py-2 md:px-6 lg:px-8">
        <Brand/><div className="flex items-center gap-2"><Link href="/mac-merkezi" className="inline-flex items-center gap-1.5 rounded-lg border px-3 py-1.5 text-xs"><ArrowLeft className="size-3.5"/>Maç Merkezi</Link><ThemeToggle/></div>
      </div>
    </header>
    <main className="page-stagger mx-auto flex w-full min-w-0 max-w-[1440px] flex-1 flex-col gap-4 px-4 py-5 md:px-6 lg:px-8">
      <nav aria-label="Oran modülü" className="flex flex-wrap gap-2 text-xs"><Link href="/oran-analizi/maclar" aria-current="page" className="rounded-md border border-primary/30 bg-primary/10 px-3 py-2 font-semibold text-primary">Maç Listesi</Link><Link href="/oran-analizi" className="rounded-md border px-3 py-2 text-muted-foreground">Oran Analizi</Link></nav>
      <div className="flex flex-col gap-3 md:flex-row md:items-end md:justify-between">
        <div><p className="font-mono text-[10px] uppercase tracking-widest text-muted-foreground">Fikstür / Oranlar</p><h1 className="text-xl font-semibold md:text-2xl">Maç Listesi</h1><p className="mt-1 text-xs text-muted-foreground">Gerçek günlük bülten · {selected.length} maç</p></div>
        <p className="flex items-start gap-2 rounded-md border border-primary/30 bg-primary/5 px-3 py-2 text-xs leading-relaxed md:max-w-md"><Info className="mt-0.5 size-4 shrink-0 text-primary"/>Piyasa sağlayıcısı henüz doğrulanmadı. Model oranları piyasa oranı olarak gösterilmez.</p>
      </div>
      <Panel className="flex flex-col gap-3 p-3 lg:flex-row lg:items-end lg:justify-between">
        <div role="group" aria-label="Tarih" className="flex flex-wrap gap-1.5">
          {['today','tomorrow'].map((d,i)=><button key={d} type="button" aria-pressed={date===d} onClick={()=>{setDate(d);setLeague('all')}} className={'rounded-md border px-3 py-2 text-xs '+(date===d?'border-primary/40 bg-primary/10 text-primary':'text-muted-foreground')}><CalendarDays className="mr-1 inline size-3.5"/>{i?'Yarın':'Bugün'} · {dayText(dayKey(i))}</button>)}
        </div>
        <div className="flex min-w-0 flex-col gap-2 sm:flex-row sm:items-end">
          <label className="flex min-w-0 flex-col gap-1 text-[10px] uppercase tracking-wider text-muted-foreground">Lig<select aria-label="Liste ligi" value={league} onChange={e=>setLeague(e.target.value)} className="h-9 min-w-0 rounded-md border bg-surface px-2 text-xs text-foreground"><option value="all">Tüm ligler</option>{leagues.map(l=><option key={l}>{l}</option>)}</select></label>
          <div role="group" aria-label="Liste pazarı" className="flex flex-wrap gap-1 rounded-md border bg-surface p-1">{markets.map(m=><button key={m.id} type="button" aria-pressed={market===m.id} onClick={()=>setMarket(m.id)} className={'rounded px-2.5 py-1.5 text-xs '+(market===m.id?'bg-primary/10 font-medium text-primary':'text-muted-foreground')}>{m.label}</button>)}</div>
        </div>
      </Panel>
      <div className="grid min-w-0 grid-cols-[minmax(0,1fr)] gap-4 xl:grid-cols-12">
        <div className="flex w-full min-w-0 max-w-full flex-col gap-4 xl:col-span-9" data-v74-fixtures="">
          {groups.length?groups.map(([lg,ms])=><MatchTable key={lg} league={lg} matches={ms} market={market}/>):
            <Panel className="p-6 text-center text-sm text-muted-foreground">{dayFailed?'Günlük bülten alınamadı.':!dayLoaded?'Maç bülteni yükleniyor…':'Seçilen tarih ve ligde maç bulunamadı.'}</Panel>}
          <p className="text-xs leading-relaxed text-muted-foreground">Üst değer açılış, alt değer doğrulanmış son kayıt içindir. Kapanış yalnızca maç öncesi son fiyat olduğu doğrulanırsa gösterilecektir. Şimdilik piyasa alanları boş.</p>
        </div>
        <Panel className="min-w-0 self-start xl:col-span-3"><PanelHeader title="En çok düşen oranlar" description="Aynı piyasa ve kaynak karşılaştırması"/>
          <div className="flex flex-col gap-3 p-4"><div className="flex min-h-36 flex-col items-center justify-center gap-2 rounded-lg border border-dashed p-4 text-center"><TrendingDown className="size-7 text-muted-foreground"/><p className="text-sm font-medium">Oran hareketi verisi yok</p><p className="text-xs text-muted-foreground">Doğrulanmış açılış ve son kayıt bulunmadığından sıralama yapılmadı.</p></div><p className="text-xs text-muted-foreground">Veri olmaması, hiç oran değişimi olmadığı anlamına gelmez.</p></div>
        </Panel>
      </div>
    </main>
  </div>
}
