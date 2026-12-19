'use client'

import { useEffect, useMemo, useState } from 'react'
import Link from 'next/link'
import { ArrowLeft, ChevronRight, Info, TrendingDown, TrendingUp, CalendarDays } from 'lucide-react'
import { Brand } from '@/components/shell/brand'
import { ThemeToggle } from '@/components/shell/theme-toggle'
import { Panel, PanelHeader } from '@/components/ds/panel'
import { TeamBadge } from '@/components/ds/football'
import { dayKey, useFeed, type Match } from '@/lib/data'
import type { Projection } from '@/lib/virtual-wallet'
import { quickFields, hasQuote, historyLines, historyRate, type HistoryMarket, LIST_FIELDS, validSummary, quote, movers, type OddsSummary } from '@/lib/odds-list'

const markets = [
  {id:'ms', label:'Maç Sonucu', columns:['1','X','2']},
  {id:'au25', label:'Alt / Üst 2,5', columns:['Alt','Üst']},
  {id:'kg', label:'Karşılıklı Gol', columns:['Var','Yok']},
  {id:'half_goals',label:'İlk yarı gol',columns:['İY 0,5 Üst']},
  {id:'over15',label:'1,5 Üst',columns:['1,5 Üst']},
  {id:'over25',label:'2,5 Üst',columns:['2,5 Üst']},
  {id:'yes',label:'KG Var',columns:['KG Var']},
  {id:'half_corners',label:'İlk yarı korner',columns:['İY korner']},
  {id:'corners',label:'MS korner',columns:['MS korner']},
  {id:'ms1',label:'MS 1',columns:['MS 1']},
  {id:'ms0',label:'MS 0',columns:['MS 0']},
  {id:'ms2',label:'MS 2',columns:['MS 2']},
] as const
type Market = typeof markets[number]['id']
const dayText = (iso:string) => new Date(iso+'T12:00:00Z').toLocaleDateString('tr-TR',{timeZone:'Europe/Istanbul',day:'numeric',month:'short',weekday:'short'})

function State({match}:{match:Match}) {
  const labels:Record<string,string> = {yaklasan:'Planlandı',canli:'Canlı',tamamlandi:'Bitti',ertelendi:'Ertelendi / iptal'}
  const label = labels[match.status] ?? 'Durum bekleniyor'
  return <div className="flex flex-col gap-1"><span className="font-mono text-xs tabular-nums">{match.time}</span>
    <span className={'text-[10px] '+(match.status==='canli'?'text-primary':'text-muted-foreground')}>{label}</span></div>
}
const fmt=(v:number|null)=>v===null?'—':v.toLocaleString('tr-TR',{minimumFractionDigits:2,maximumFractionDigits:2})
const stamp=(s:string)=>new Date(s).toLocaleString('tr-TR',{timeZone:'Europe/Istanbul',day:'2-digit',month:'2-digit',hour:'2-digit',minute:'2-digit'})
const delta=(v:number)=> (v>0?'+':'')+v.toLocaleString('tr-TR',{minimumFractionDigits:2,maximumFractionDigits:2})+'%'
function QuoteCell({selection,field,summary}:{selection:string;field:string;summary:OddsSummary|null}) {
  const q=quote(summary,field)
  const empty=q.first===null&&q.latest===null
  return <div className="flex flex-col items-end gap-0.5 font-mono tabular-nums text-muted-foreground" aria-label={selection+(empty?': piyasa verisi yok':': piyasa gözlemi')}>
    <span className="text-[11px]" title={summary?'İlk gözlem '+stamp(summary.first.observed_at):'İlk gözlem yok'}>{fmt(q.first)}</span>
    <span className={'text-sm '+(q.change!==null&&q.change<0?'text-primary':q.change!==null&&q.change>0?'text-destructive':'text-foreground')} title={summary?'Son gözlem '+stamp(summary.latest.observed_at):'Son gözlem yok'}>{fmt(q.latest)}</span>
    {q.change!==null&&Math.abs(q.change)>=0.005&&<span className={'text-[9px] '+(q.change<0?'text-primary':'text-destructive')}>{delta(q.change)}</span>}
  </div>
}
type Rates = Map<string,NonNullable<ReturnType<typeof historyRate>>>
function detail(id:string,market:Market){
  const tab=market==='corners'?'korner':market.startsWith('half_')?'iy':
    market==='kg'||market==='yes'?'kg':market.startsWith('ms')?'ms':'gol'
  return '/oran-analizi?mac='+encodeURIComponent(id)+'&pazar='+tab
}
function MatchTable({league,matches,market,rates}:{league:string;matches:Match[];market:Market;rates:Rates}) {
  const columns = markets.find(m=>m.id===market)!.columns
  const fields=LIST_FIELDS[market]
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
          {columns.map(c=><th key={c} scope="col" className="w-24 px-3 py-2 text-right font-normal"><span className="block text-foreground">{c}</span><span className="block whitespace-nowrap normal-case tracking-normal">{fields?'İlk / Son':'Geçmiş sıklık'}</span></th>)}
          <th scope="col" className="px-3 py-2 text-right font-normal">Analiz</th>
        </tr></thead>
        <tbody className="block min-w-0 md:table-row-group">{matches.map(m=>{const summary=validSummary(m.oddsSummary,m.kickoff);const stat=rates.get(m.id);return <tr key={m.id} data-fixture-id={m.id} className="grid min-w-0 grid-cols-6 gap-x-1 border-b last:border-0 hover:bg-muted/20 md:table-row">
          <td className="col-span-2 min-w-0 px-3 py-2 md:py-3"><State match={m}/></td>
          <th scope="row" className="col-span-4 min-w-0 px-2 py-2 text-left font-normal md:py-3">
            <div className="flex min-w-0 flex-col gap-1.5">
              {([m.home,m.away] as const).map((t,i)=><div key={i} className="flex items-center gap-2">
                <TeamBadge name={t.name} short={t.short} size="sm"/>
                <span className="min-w-0 flex-1 break-words text-xs font-medium">{t.name}</span>
                {Array.isArray(m.score)&&m.score.length===2&&m.score.every(x=>Number.isInteger(x)&&x>=0)&&<span className="font-mono text-xs font-semibold tabular-nums">{m.score[i]}</span>}
              </div>)}
            </div>
            {fields&&summary&&<p className="mt-1 text-[10px] text-muted-foreground">{summary.observations} gözlem · son {stamp(summary.latest.observed_at)}</p>}
          </th>
          {stat?<td className="col-span-3 px-3 py-2 text-right font-mono text-sm text-primary">
            %{(100*stat.rate).toLocaleString('tr-TR',{maximumFractionDigits:1})}
            <span className="block text-[10px] text-muted-foreground">{stat.sample.join(' / ')} maç</span>
          </td>:columns.map((c,i)=><td key={c} className="col-span-1 min-w-0 px-1 py-2 md:px-3 md:py-3"><span className="block text-right text-[10px] text-muted-foreground md:hidden">{c}</span><QuoteCell selection={c} field={fields[i]} summary={summary}/></td>)}
          <td className="col-span-3 col-start-4 min-w-0 px-2 py-2 text-right md:px-3 md:py-3"><Link href={detail(m.id,market)} className="inline-flex items-center gap-1 whitespace-nowrap rounded-md border border-primary/40 px-2 py-1.5 text-xs text-primary hover:bg-primary/10">Analiz <ChevronRight className="size-3"/><span className="sr-only">{m.home.name+' – '+m.away.name}</span></Link></td>
        </tr>})}</tbody>
      </table>
    </div>
  </section>
}
export default function OddsFixturesPage(){
  const {today,tomorrow,loaded,failed,tomorrowLoaded,tomorrowFailed,oddsStatuses}=useFeed(true)
  const [date,setDate]=useState('today'), [league,setLeague]=useState('all'), [market,setMarket]=useState<Market>('ms')
  const matches=date==='today'?today:tomorrow
  const dayLoaded=date==='today'?loaded:tomorrowLoaded, dayFailed=date==='today'?failed:tomorrowFailed
  const leagues=Array.from(new Set(matches.map(m=>m.league))).sort((a,b)=>a.localeCompare(b,'tr'))
  const history=market in historyLines ? market as HistoryMarket : null
  const [threshold,setThreshold]=useState(0)
  const line=history?historyLines[history][threshold]??historyLines[history][0]:0
  const day=history?dayKey(date==='today'?0:1):''
  const [batch,setBatch]=useState<{day:string;items:Projection[];error?:boolean}>()
  useEffect(()=>{
    if(!day)return
    const controller=new AbortController()
    fetch('/api/v1/coupon-models?day='+day,{cache:'no-store',signal:AbortSignal.any([controller.signal,AbortSignal.timeout(65000)])})
      .then(r=>r.ok?r.json():null).then(body=>{
        if(body?.state!=='READY'||!Array.isArray(body.items))throw Error()
        if(!controller.signal.aborted)setBatch({day,items:body.items})
      }).catch(()=>{if(!controller.signal.aborted)setBatch({day,items:[],error:true})})
    return ()=>controller.abort()
  },[day])
  const visible=matches.filter(m=>league==='all'||m.league===league)
  const rates:Rates=new Map()
  if(history&&batch?.day===day){
    const now=Date.now()
    for(const m of visible){
      const stat=historyRate(m,batch.items,history,line,now)
      if(stat)rates.set(m.id,stat)
    }
  }
  const selected=history?visible.filter(m=>rates.has(m.id)).sort((a,b)=>rates.get(b.id)!.rate-rates.get(a.id)!.rate):
    !(market in quickFields)?visible:
    visible.filter(m=>hasQuote(validSummary(m.oddsSummary,m.kickoff),market))
  const ranked=movers(selected,market)
  const count=selected.filter(m=>hasQuote(validSummary(m.oddsSummary,m.kickoff),market)).length
  const oddsStatus=oddsStatuses[date==='today'?0:1]
  const groups=useMemo(()=>{
    const result=new Map<string,Match[]>()
    const time=(m:Match)=>Number.isFinite(m.kickoff)?m.kickoff:Infinity
    const sorted=[...selected].sort((a,b)=>a.league.localeCompare(b.league,'tr')||(history?0:time(a)-time(b)))
    for(const m of sorted)result.set(m.league,[...(result.get(m.league)??[]),m])
    return [...result.entries()]
  },[selected,history])
  return <div className="flex min-h-dvh w-full min-w-0 flex-col">
    <header className="border-b bg-background/85 backdrop-blur">
      <div className="mx-auto flex min-h-16 w-full max-w-[1440px] flex-wrap items-center justify-between gap-2 px-4 py-2 md:px-6 lg:px-8">
        <Brand/><div className="flex items-center gap-2"><Link href="/mac-merkezi" className="inline-flex items-center gap-1.5 rounded-lg border px-3 py-1.5 text-xs"><ArrowLeft className="size-3.5"/>Maç Merkezi</Link><ThemeToggle/></div>
      </div>
    </header>
    <main className="page-stagger mx-auto flex w-full min-w-0 max-w-[1440px] flex-1 flex-col gap-4 px-4 py-5 md:px-6 lg:px-8">
      <nav aria-label="Oran modülü" className="flex flex-wrap gap-2 text-xs"><Link href="/oran-analizi/maclar" aria-current="page" className="rounded-md border border-primary/30 bg-primary/10 px-3 py-2 font-semibold text-primary">Maç Listesi</Link><span className="self-center px-2 text-muted-foreground">Oran analizi için maç seçin</span></nav>
      <div className="flex flex-col gap-3 md:flex-row md:items-end md:justify-between">
        <div><p className="font-mono text-[10px] uppercase tracking-widest text-muted-foreground">Fikstür / Oranlar</p><h1 className="text-xl font-semibold md:text-2xl">Maç Listesi</h1><p className="mt-1 text-xs text-muted-foreground">Gerçek günlük bülten · {selected.length} maç</p></div>
        <p className="flex items-start gap-2 rounded-md border border-primary/30 bg-primary/5 px-3 py-2 text-xs leading-relaxed md:max-w-md"><Info className="mt-0.5 size-4 shrink-0 text-primary"/> {history?'Geçmiş sıklık · İki takımın geçmiş yüzdelerinin ortalaması. Takım başına en az 5 maç gerekir.': 'Bzzoiro konsensüs · '+count+'/'+visible.length+' maçta seçilen pazara ait oran var.'}</p>
      </div>
      <Panel className="flex flex-col gap-3 p-3">
        <div role="group" aria-label="Tarih" className="flex flex-wrap gap-1.5">
          {['today','tomorrow'].map((d,i)=><button key={d} type="button" aria-pressed={date===d} onClick={()=>{setDate(d);setLeague('all')}} className={'rounded-md border px-3 py-2 text-xs '+(date===d?'border-primary/40 bg-primary/10 text-primary':'text-muted-foreground')}><CalendarDays className="mr-1 inline size-3.5"/>{i?'Yarın':'Bugün'} · {dayText(dayKey(i))}</button>)}
        </div>
        <div className="flex min-w-0 flex-col gap-2 ">
          <label className="flex min-w-0 flex-col gap-1 text-[10px] uppercase tracking-wider text-muted-foreground">Lig<select aria-label="Liste ligi" value={league} onChange={e=>setLeague(e.target.value)} className="h-9 min-w-0 rounded-md border bg-surface px-2 text-xs text-foreground"><option value="all">Tüm ligler</option>{leagues.map(l=><option key={l}>{l}</option>)}</select></label>
          <div role="group" aria-label="Liste pazarı" className="flex flex-wrap gap-1 rounded-md border bg-surface p-1">{markets.map(m=><button key={m.id} type="button" aria-pressed={market===m.id} onClick={()=>{setMarket(m.id);setThreshold(0)}} className={'rounded px-2.5 py-1.5 text-xs '+(market===m.id?'bg-primary/10 font-medium text-primary':'text-muted-foreground')}>{m.label}</button>)}</div>
        </div>
        {history&&<div className="flex flex-wrap items-center gap-2 text-xs">
          <span>{markets.find(m=>m.id===history)!.label}</span>
          {historyLines[history].map((n,i)=><button key={n} type="button" aria-pressed={line===n} onClick={()=>setThreshold(i)}
            className={'rounded-md border px-3 py-2 '+(line===n?'border-primary/40 bg-primary/10 text-primary':'text-muted-foreground')}>{n},5 Üst</button>)}
        </div>}
      </Panel>
      <div className="grid min-w-0 grid-cols-[minmax(0,1fr)] gap-4 xl:grid-cols-12">
        <div className="flex w-full min-w-0 max-w-full flex-col gap-4 xl:col-span-9" data-v74-fixtures="">
          {groups.length?groups.map(([lg,ms])=><MatchTable key={lg} league={lg} matches={ms} market={market} rates={rates}/>):
            <Panel className="p-6 text-center text-sm text-muted-foreground">{dayFailed?'Günlük bülten alınamadı.':!dayLoaded?'Maç bülteni yükleniyor…':!visible.length?'Seçilen tarih ve ligde maç bulunamadı.':history?batch?.day!==day?'Geçmiş maçlar yükleniyor…':batch.error?'Arşiv verileri alınamadı.':'Bu pazarda iki takım için yeterli geçmişi olan yaklaşan maç yok.':oddsStatus==='LOADING'?'Oranlar yükleniyor…':'Bu filtre için doğrulanmış oran yok.'}</Panel>}
          {!history&&<p className="text-xs leading-relaxed text-muted-foreground">Üst değer ilk, alt değer son doğrulanmış gözlemdir. Kesin açılış/kapanış değildir. Eksik veriler boş kalır. {oddsStatus==='LOADING'?'Maç öncesi oranlar yükleniyor…':oddsStatus==='ARCHIVE_UNAVAILABLE'?'Oran arşivi doğrulanamadı.':!count?'Bu seçimde doğrulanmış oran kaydı yok.':''}</p>}
        </div>
        {history?<aside className="text-xs leading-relaxed text-muted-foreground xl:col-span-3">Geçmiş sıklık bir piyasa oranı değildir. Örnek sayıları ev sahibi ve deplasman takımı sırasındadır. Her ligde en yüksek yüzdeler önce gösterilir.</aside>:<aside className="flex min-w-0 flex-col gap-4 self-start xl:col-span-3">
          {([{title:'En çok düşen oranlar',items:ranked.down,Icon:TrendingDown,tone:'text-primary'},{title:'En çok yükselen oranlar',items:ranked.up,Icon:TrendingUp,tone:'text-destructive'}]).map(({title,items,Icon,tone})=><Panel key={title} className="min-w-0"><PanelHeader title={title} description="Seçilen pazar · ilk ve son gözlem"/>
            <div className="flex flex-col gap-2 p-3" data-odds-movers={title}>
              {items.length?items.map(item=><Link key={item.match.id+item.field} href={detail(item.match.id,market)} className="rounded-md border p-2 hover:bg-muted/20">
                <div className="flex items-center justify-between gap-2"><span className="min-w-0 break-words text-xs font-medium">{item.match.home.name} – {item.match.away.name}</span><span className={'shrink-0 font-mono text-xs '+tone}>{delta(item.change)}</span></div>
                <p className="mt-1 text-[11px] text-muted-foreground">{markets.find(m=>m.id===market)!.columns[item.index]} · {fmt(item.first)} → {fmt(item.latest)}</p>
              </Link>):<div className="flex min-h-24 flex-col items-center justify-center gap-2 rounded-lg border border-dashed p-3 text-center"><Icon className="size-6 text-muted-foreground"/><p className="text-sm font-medium">Oran hareketi verisi yok</p><p className="text-xs text-muted-foreground">Bu yönde doğrulanmış değişim bulunamadı.</p></div>}
              <p className="text-[10px] text-muted-foreground">En az iki farklı sağlayıcı sorgulama zamanı ve iki geçerli oran gerekir. Göreli değişim, sonuç tahmini değildir.</p>
            </div>
          </Panel>)}
        </aside>}
      </div>
    </main>
  </div>
}
