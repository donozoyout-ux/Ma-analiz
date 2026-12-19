'use client'

import { Suspense, useEffect, useState, type ReactNode } from 'react'
import { useRouter, useSearchParams } from 'next/navigation'
import { ConsensusHistory } from '@/components/match/consensus-history'
import { observations, marketSnapshot, type OddsObservation } from '@/lib/odds-history'
import { useArchiveModel, type Model } from '@/components/analyst/archive-lab'
import { validSummary } from '@/lib/odds-list'
import { MARKET_FIELDS } from '@/lib/odds-history'
import Link from 'next/link'
import { ArrowLeft, ArrowRight, Clock, Info, RefreshCw } from 'lucide-react'
import { Brand } from '@/components/shell/brand'
import { ThemeToggle } from '@/components/shell/theme-toggle'
import { Panel, PanelHeader } from '@/components/ds/panel'
import { TeamBadge, FormStrip } from '@/components/ds/football'
import { StatusPill } from '@/components/ds/status'
import { reportFor, useFeed, withReport, type Match, type Report } from '@/lib/data'

// Adapted from the supplied v0 odds terminal. No sample-data imports or
// generated quote history. Separate archive frequencies from model outputs.
type Card = NonNullable<Report['analysis']>['cards'][number]
const tabs = [
  ['ms', 'Maç Sonucu'], ['gol', 'Gol'], ['iy', 'İlk Yarı'],
  ['kg', 'Karşılıklı Gol'], ['handikap', 'Handikap'], ['korner', 'Korner'],
  ['sari', 'Sarı Kart'], ['kirmizi', 'Kırmızı Kart'], ['skor', 'Muhtemel Skor'],
] as const
type Tab = (typeof tabs)[number][0]
function group(c: Card): Tab | null {
  if (c.key === '1x2') return 'ms'
  if (/^o[123]5$/.test(c.key)) return 'gol'
  if (c.key === 'btts') return 'kg'
  if (c.key === 'asian'||c.key.startsWith('margin_')) return 'handikap'
  if (c.key.startsWith('first_half_corners')) return 'iy'
  if (c.key.startsWith('corners')) return 'korner'
  if (c.key.startsWith('yellow_cards')) return 'sari'
  if (c.key.startsWith('red_cards')) return 'kirmizi'
  if (c.key === 'scores') return 'skor'
  return null
}
function probabilities(c: Card): number[] | null {
  const p = c.values
  if (!p || !p.length || p.length !== c.labels.length ||
      p.some(v=>typeof v !== 'number' || !Number.isFinite(v) || v < 0 || v > 1) ||
      Math.abs(p.reduce((a,b)=>a+b,0)-1) > 1e-6) return null
  return p
}
function fmt(v: number | null, digits = 2) {
  return v === null || !Number.isFinite(v) ? '—' :
    v.toLocaleString('tr-TR',{minimumFractionDigits:digits,maximumFractionDigits:digits})
}
const pct = (v: number | null) => v === null ? '—' : '%' + fmt(v*100,1)
const theoretical = (v: number | null) => v !== null && v > 0 && Number.isFinite(1/v) ? 1/v : null
const stamp = (v?: string) => v && Number.isFinite(Date.parse(v)) ?
  new Date(v).toLocaleString('tr-TR',{timeZone:'Europe/Istanbul'}) : '—'

function Empty({ title, description }: { title: string; description: string }) {
  return <div className="flex min-h-24 flex-col items-center justify-center gap-2 rounded-md border border-dashed p-5 text-center">
    <Info className="size-5 text-muted-foreground" aria-hidden="true"/>
    <p className="text-sm font-medium">{title}</p>
    <p className="max-w-sm text-xs leading-relaxed text-muted-foreground">{description}</p>
  </div>
}
function Field({label,value,onChange,children}: {
  label:string;value:string;onChange:(v:string)=>void;children:ReactNode
}) {
  return <label className="flex min-w-0 flex-col gap-1">
    <span className="font-mono text-[10px] uppercase tracking-widest text-muted-foreground">{label}</span>
    <select value={value} onChange={e=>onChange(e.target.value)}
      className="h-10 w-full min-w-0 rounded-md border bg-surface px-2.5 text-sm text-foreground">{children}</select>
  </label>
}
function HeaderTeam({team,away=false,logoUrl}: {team:Match['home'];away?:boolean;logoUrl?:string}) {
  return <div className={'flex min-w-0 flex-col gap-2 '+(away?'items-end text-right md:flex-row-reverse':'items-start md:flex-row')}>
    <TeamBadge name={team.name} short={team.short} size="lg" logoUrl={logoUrl}/>
    <div className={'flex min-w-0 flex-col gap-2 '+(away?'items-end':'items-start')}>
      <p className="break-words text-sm font-semibold md:text-lg">{team.name}</p>
      {team.form.length > 0 ? <FormStrip form={team.form.slice(-5)} label={team.name}/> :
        <span className="text-xs text-muted-foreground">Form verisi yok</span>}
      <span className="font-mono text-[10px] text-muted-foreground">{team.form.length ? 'Arşiv örneği: '+team.form.slice(-5).length+'/5' : 'Son 5 · —'}</span>
    </div>
  </div>
}
const historyFields:Partial<Record<Tab, [string,string][]>>={
  iy:[['half_goals','İlk yarı gol'],['half_corners','İlk yarı korner'],['half_yellow','İlk yarı sarı kart']],
  korner:[['corners','Korner'],['half_corners','İlk yarı korner'],['second_corners','İkinci yarı korner']],
  sari:[['yellow','Sarı kart'],['half_yellow','İlk yarı sarı kart']],
  kirmizi:[['red','Kırmızı kart'],['half_red','İlk yarı kırmızı kart']],
}
function historyRows(d:Model|undefined,tab:Tab){
  return (historyFields[tab]??[]).flatMap(([key,title])=>{
    const stats=d?.metrics.map(team=>team[key])??[]
    if(!stats.some(m=>m?.n>=5 && Number.isFinite(m.total)))return []
    const lines=[...new Set(stats.flatMap(m=>Object.keys(m??{}).filter(k=>k.startsWith('over'))))].sort((a,b)=>Number(a.slice(4))-Number(b.slice(4)))
    return [{key,title,stats,lines}]
  })
}

function HistoryTable({data,tab}:{data:Model;tab:Tab}){
  const rows=historyRows(data,tab)
  if(!rows.length)return null
  return <section className="space-y-3" aria-label="Geçmiş maç istatistikleri">
    <div><h3 className="text-sm font-semibold">Son 10 maç · Doğrulanmış kayıtlar</h3>
      <p className="mt-1 text-xs leading-relaxed text-muted-foreground">Her sütun o takımın maçlarındaki iki takımın toplamını gösterir. Yüzdeler geçmiş maçlarda eşiğin aşılma sıklığıdır.</p></div>
    {rows.map(({key,title,stats,lines})=><table key={key} className="w-full table-fixed text-right text-xs">
      <caption className="mb-2 text-left text-sm font-medium text-primary">{title}</caption>
      <thead><tr><th className="w-[32%] text-left font-normal text-muted-foreground">Örnek</th>
        {data.teams.map((team,i)=><th key={i} className="break-words px-1 pb-2">{team}<span className="block font-normal text-muted-foreground">{stats[i]?.n??0} maç</span></th>)}</tr></thead>
      <tbody>{['total','own','against',...lines].map(field=><tr key={field} className="border-t">
        <th className="py-2.5 text-left font-normal text-muted-foreground">{field==='total'?'Maç ortalaması':field==='own'?'Takım ort.':field==='against'?'Rakip ort.':field.slice(4)+',5 üst'}</th>
        {stats.map((m,i)=><td key={i} className="px-1 font-mono">{!m||m.n<5||!Number.isFinite(m[field])?'—':field.startsWith('over')?pct(m[field]):fmt(m[field])}</td>)}
      </tr>)}</tbody>
    </table>)}
    <p className="text-xs text-muted-foreground">En az 5 kayıt gerekir. Eksik veriler sıfır sayılmaz.</p>
  </section>
}

function ScoreGrid({card,p}: {card:Card;p:number[]}) {
  const byScore = new Map(card.labels.map((label,i)=>[label.replace(/[–−]/g,'-'),p[i]]))
  return <figure className="flex flex-col gap-2">
    <figcaption className="font-mono text-[10px] uppercase tracking-wider text-muted-foreground">Model skor dağılımı · satır: ev, sütun: dep. Gösterilen skorlar ve diğer sonuçlar aşağıda listelenir.</figcaption>
    <div className="grid w-full max-w-sm grid-cols-[auto_repeat(4,minmax(0,1fr))] gap-1 text-xs font-mono">
      <span/>{[0,1,2,3].map(n=><span key={n} className="text-center text-muted-foreground">{n}</span>)}
      {[0,1,2,3].map(h=><div key={h} className="contents"><span className="self-center text-muted-foreground">{h}</span>
        {[0,1,2,3].map(a=>{const v=byScore.get(h+'-'+a)??null;return <div key={a}
          title={h+'-'+a+': '+pct(v)} className="flex h-9 items-center justify-center rounded border tabular-nums"
          style={v===null?undefined:{backgroundColor:'color-mix(in srgb, var(--primary) '+Math.round(v*100)+'%, transparent)'}}>{pct(v)}</div>})}
      </div>)}
    </div>
  </figure>
}
function MarketTable({card,updated,rows}: {card:Card;updated?:string;rows:OddsObservation[]}) {
  const p=probabilities(card)
  const quote=marketSnapshot(rows,card.key,card.labels)
  return <section className="flex flex-col gap-3">
    <div className="flex flex-wrap justify-between gap-2"><h3 className="text-sm font-semibold">{card.title}</h3>
      <span className="text-xs text-muted-foreground">{card.model}{card.samples.length>0?' · Ev/Dep örneği '+card.samples.join(' / '):''}</span></div>
    {!p&&quote?.current.some(v=>v!==null)?<div className="space-y-2">
      {card.labels.map((label,i)=><div className="flex justify-between gap-2 border-b py-2" key={label}><strong>{label}</strong><span>İlk {fmt(quote.first[i])} · Son {fmt(quote.current[i])}</span><b>{pct(quote.normalized?.[i]??null)}</b></div>)}
      <p className="text-xs text-muted-foreground">Yüzdeler marjı çıkarılmış piyasa olasılığıdır. Model tahmini varsa ayrıca gösterilir.</p>
    </div>:!p ? <Empty title="Model verisi yetersiz" description="Bu pazar için geçerli olasılık kaydı bulunamadı."/> :
      <>
        {card.key==='scores' && <><ScoreGrid card={card} p={p}/><p className="text-xs text-muted-foreground">Diğer, birden fazla skorun toplam olasılığıdır; tek bir skor oranı değildir.</p></>}
        <div className="-mx-3 overflow-x-auto px-3">
          <table className="w-full min-w-[640px] text-sm">
            <caption className="sr-only">{card.title} model ve piyasa karşılaştırması</caption>
            <thead><tr className="border-b text-[10px] uppercase tracking-wide text-muted-foreground">
              {['Seçim','Model olasılığı','Model oranı','İlk gözlem','Son gözlem','Normalize piyasa','Fark (puan)'].map((label,i)=>
                <th scope="col" key={label} className={'px-2 py-2 font-medium '+(i<2?'text-left':'text-right')}>{label}</th>)}
            </tr></thead>
            <tbody>{card.labels.map((label,i)=><tr key={i} className="border-b last:border-0">
              <th scope="row" className="px-2 py-2.5 text-left font-medium">{label}</th>
              <td className="px-2 py-2.5"><div className="flex items-center gap-2"><div className="h-1.5 w-16 overflow-hidden rounded-full bg-muted">
                <div className="h-full rounded-full bg-primary" style={{width:p[i]*100+'%'}}/></div><span className="font-mono tabular-nums">{pct(p[i])}</span></div></td>
              <td className="px-2 py-2.5 text-right font-mono text-primary">{card.key==='scores' && label==='Diğer' ? '—' : fmt(theoretical(p[i]))}</td>
              <td className="px-2 py-2.5 text-right font-mono">{fmt(quote?.first[i]??null)}</td><td className="px-2 py-2.5 text-right font-mono">{fmt(quote?.current[i]??null)}</td><td className="px-2 py-2.5 text-right font-mono">{pct(quote?.normalized?.[i]??null)}</td><td className="px-2 py-2.5 text-right font-mono">{fmt(quote?.normalized ? (p[i]-quote.normalized[i])*100 : null,1)}</td>
            </tr>)}</tbody>
          </table>
        </div>
        <dl className="grid grid-cols-2 gap-px overflow-hidden rounded-md border bg-border text-xs md:grid-cols-4">
          {[['Ters oran toplamı',quote?.sum!=null?pct(quote.sum):'—'],['Son piyasa gözlemi',stamp(quote?.observedAt)],['Model kaynağı',card.model],['Model kayıt zamanı',stamp(updated)]].map(([label,value])=>
            <div key={label} className="min-w-0 bg-surface px-3 py-2"><dt className="text-[10px] uppercase text-muted-foreground">{label}</dt><dd className="mt-1 break-words">{value}</dd></div>)}
        </dl>
      </>}
    </section>
}
function Block({title,children,className=''}:{title:string;children:ReactNode;className?:string}) {
  return <section className={'flex min-w-0 flex-col gap-3 rounded-md border bg-surface p-3 '+className}>
    <h3 className="font-mono text-[10px] uppercase tracking-widest text-muted-foreground">{title}</h3>{children}
  </section>
}

export default function OddsPage() {
  return <Suspense fallback={<p role="status">Maç listesi yükleniyor…</p>}><OddsEntry/></Suspense>
}
function OddsEntry() {
  const router = useRouter()
  const requested = useSearchParams().get('mac')?.trim() ?? ''
  useEffect(() => {
    if (!requested) router.replace('/oran-analizi/maclar')
  }, [requested, router])
  return requested ? <OddsDetail key={requested} requested={requested}/> : <p role="status">Maç listesi yükleniyor…</p>
}
function OddsDetail({requested}:{requested:string}) {
  const {today,tomorrow,loaded,failed}=useFeed(true)
  const [date,setDate]=useState('all'), [league,setLeague]=useState('all'), [id,setId]=useState(requested)
  const initialTab=useSearchParams().get('pazar')
  const [market,setMarket]=useState<Tab>(tabs.find(([key])=>key===initialTab)?.[0]??'ms')
  const [historyRange,setHistoryRange]=useState('all')
  const [report,setReport]=useState<Report>(), [error,setError]=useState(false), [attempt,retry]=useState(0)
  const matches=[...today,...tomorrow]
  const dates=[...new Set(matches.map(m=>m.iso))].sort()
  const byDate=matches.filter(m=>date==='all'||m.iso===date)
  const leagues=[...new Set(byDate.map(m=>m.league))].sort()
  const filtered=byDate.filter(m=>league==='all'||m.league===league)
  const fixture=id ? filtered.find(m=>m.id===id) : undefined
  useEffect(()=>{
    let active=true
    setReport(undefined);setError(false)
    if(fixture) reportFor(fixture).then(r=>{if(active)setReport(r)}).catch(()=>{if(active)setError(true)})
    return ()=>{active=false}
  },[fixture?.id,fixture?.iso,attempt])
  const data=fixture && report?.id===fixture.id ? report : undefined
  const analysis=data?.analysis
  const archive=useArchiveModel(fixture,'10','all')
  const d=archive.d
  const saved=observations(data?.odds_history,fixture?.kickoff??NaN)
  const quotes=fixture?validSummary(fixture.oddsSummary,fixture.kickoff):null
  const live=quotes?(quotes.distinct_polls>1?[quotes.first,quotes.latest]:[quotes.latest]):[]
  const oddsRows=[...new Map([...saved,...live].map(r=>[Date.parse(r.provider_last_polled_at),r])).values()].sort((a,b)=>Date.parse(a.observed_at)-Date.parse(b.observed_at))
  // Use the existing adapter only with its required sample windows.
  const match=fixture && data && data.teams.every(t=>t.samples['all-5']?.form && t.samples['all-5']?.metrics) ? withReport(fixture,data) : fixture
  const cards:Card[]=[...(analysis?.cards??[])]
  const sim=d?.simulation
  const season=d?.season_model
  const modelKeys:Record<string,string>={'1x2':'1X2',o15:'OVER_1.5',o25:'OVER_2.5',o35:'OVER_3.5',btts:'BTTS'}
  for(const [key,spec] of Object.entries(MARKET_FIELDS)){
    const old=cards.findIndex(c=>c.key===key)
    if(old>=0&&probabilities(cards[old]))continue
    const preview=season?.probabilities[modelKeys[key]]
    const yes=sim?({o15:sim.over15,o25:sim.over25,o35:sim.over35,btts:sim.btts} as Record<string,number>)[key]:null
    const values=preview??(sim?(key==='1x2'?sim.outcomes.map(v=>v/sim.trials):yes==null?null:[1-yes/sim.trials,yes/sim.trials]):null)
    if(!values&&!marketSnapshot(oddsRows,key,spec.labels)?.current.some(p=>p!==null))continue
    const card={key,title:spec.title,labels:spec.labels,values,samples:(preview?season?.sample:d?.sample)??[],model:preview?'V10 · Sezon önizlemesi':values?'Arşiv simülasyonu':'Bzzoiro · Piyasa'}
    if(old<0)cards.push(card)
    else cards[old]=card
  }
  if(sim && sim.trials>0){
    const add=(key:string,title:string,labels:string[],counts:number[])=>{
      if(counts.some(n=>!Number.isInteger(n)||n<0)||counts.reduce((a,b)=>a+b,0)!==sim.trials)return
      if(!cards.some(c=>c.key===key&&probabilities(c)))cards.push({key,title,labels,values:counts.map(n=>n/sim.trials),samples:d?.sample??[],model:'Arşiv simülasyonu'})
    }
    for(const [key,label,n] of [['home','Ev',sim.home_by_two],['away','Deplasman',sim.away_by_two]] as const){
      if(n!=null)add('margin_'+key,label+' −1,5 handikap',['En az 2 farkla kazanır','Diğer sonuçlar'],[n,sim.trials-n])
    }
    if(sim.top.length)add('scores','Muhtemel skorlar',[...sim.top.map(r=>r.score.join('-')),'Diğer'],
      [...sim.top.map(r=>r.count),sim.trials-sim.top.reduce((sum,r)=>sum+r.count,0)])
  }
  const available=cards.filter(c=>probabilities(c)!==null||marketSnapshot(oddsRows,c.key,c.labels)?.current.some(v=>v!==null))
  const visibleTabs=tabs.filter(([key])=>available.some(c=>group(c)===key)||historyRows(d,key).length>0)
  const active=visibleTabs.some(([key])=>key===market)?market:visibleTabs[0]?.[0]??'ms'
  const shown=available.filter(c=>group(c)===active)
  const history=historyRows(d,active)
  const selected=shown.length===1 ? shown[0] : undefined
  const pending=!!fixture&&((!data&&!error)||(!archive.failed&&!d))
  return <div className="flex min-h-dvh flex-col">
    <header className="border-b bg-background/85 backdrop-blur">
      <div className="mx-auto flex h-16 w-full max-w-[1440px] items-center justify-between gap-3 px-4 md:px-6 lg:px-8">
        <Brand/><div className="flex items-center gap-2"><Link href="/" className="inline-flex items-center gap-1.5 rounded-lg border px-3 py-1.5 text-xs font-medium"><ArrowLeft className="size-3.5"/>Ana sayfa</Link><ThemeToggle/></div>
      </div>
    </header>
    <main className="page-stagger mx-auto flex w-full min-w-0 max-w-[1440px] flex-1 flex-col gap-4 px-4 py-5 md:px-6 lg:px-8">
      <nav aria-label="Oran modülü" className="flex flex-wrap gap-2 text-xs"><Link href="/oran-analizi/maclar" className="rounded-md border px-3 py-2 text-muted-foreground">Maç Listesi</Link><span aria-current="page" className="rounded-md border border-primary/30 bg-primary/10 px-3 py-2 font-semibold text-primary">Oran Analizi</span></nav>
      <div className="flex flex-col gap-3 md:flex-row md:items-end md:justify-between">
        <div><p className="font-mono text-[10px] uppercase tracking-widest text-muted-foreground">Analiz / Oranlar</p><h1 className="text-xl font-semibold md:text-2xl">Oran Analizi</h1></div>
        <p className="flex items-start gap-2 rounded-md border border-primary/30 bg-primary/5 px-3 py-2 text-xs leading-relaxed md:max-w-md"><Info className="mt-0.5 size-3.5 shrink-0 text-primary"/>Kayıtlı tahminler, sezon önizlemeleri ve piyasa gözlemleri ayrı etiketlenir. Olasılık sonuç garantisi değildir.</p>
      </div>
      <Panel className="flex flex-col gap-4 p-4">
        <div className="grid gap-3 sm:grid-cols-[1fr_1fr_2fr]">
          <Field label="Tarih" value={date} onChange={v=>{setDate(v);setLeague('all');setId('')}}><option value="all">Bugün ve yarın</option>{dates.map(d=><option key={d} value={d}>{d.split('-').reverse().join('.')}</option>)}</Field>
          <Field label="Lig" value={league} onChange={v=>{setLeague(v);setId('')}}><option value="all">Tüm ligler</option>{leagues.map(l=><option key={l}>{l}</option>)}</Field>
          <Field label="Maç" value={fixture?.id??''} onChange={setId}>{!fixture&&<option value="">Maç seçin</option>}{filtered.map(m=><option key={m.id} value={m.id}>{m.date} · {m.time} · {m.home.name} – {m.away.name}</option>)}</Field>
        </div>
        {match&&<div className="grid grid-cols-[minmax(0,1fr)_minmax(0,88px)_minmax(0,1fr)] items-center gap-2 border-t pt-4 sm:grid-cols-[minmax(0,1fr)_auto_minmax(0,1fr)] md:gap-6">
          <HeaderTeam team={match.home} logoUrl={data?.teams[0]?.logo_url}/>
          <div className="flex flex-col items-center gap-2 text-center"><span className="text-xs text-muted-foreground">{match.league}</span>
            <span className="flex items-center gap-1 font-mono text-lg font-semibold"><Clock className="size-3.5"/>{match.time}</span>
            <span className="text-xs text-muted-foreground">{match.date}</span>
            <Link href={'/mac-analisti?mac='+encodeURIComponent(match.id)} className="inline-flex items-center gap-1 text-xs text-primary">Maç analizi <ArrowRight className="size-3"/></Link>
          </div><HeaderTeam team={match.away} away logoUrl={data?.teams[1]?.logo_url}/>
        </div>}
      </Panel>
      {failed&&!fixture ? <Empty title="Maç bülteni alınamadı" description="Bağlantıyı kontrol edin ve sayfayı yenileyin."/> :
        !loaded&&!fixture ? <p role="status">Maç bülteni yükleniyor…</p> :
        !fixture ? <Empty title={id?"Seçilen maç bulunamadı":filtered.length?"Maç seçin":"Seçilen tarih ve ligde maç yok"} description="Farklı bir tarih, lig veya maç seçin."/> :
        <>
          <div className="grid gap-4 xl:grid-cols-12">
            <Panel className="flex min-w-0 flex-col xl:col-span-7">
              <PanelHeader title="Oran karşılaştırma" action={<StatusPill tone="neutral">{visibleTabs.length} kategori</StatusPill>}/>
              <div className="border-b px-2"><div role="group" aria-label="Pazarlar" className="flex flex-wrap">
                {visibleTabs.map(([key,label])=><button key={key} type="button" aria-pressed={active===key} onClick={()=>setMarket(key)}
                  className={'relative flex items-center gap-1.5 whitespace-nowrap px-3 py-2.5 text-sm '+(active===key?'text-foreground':'text-muted-foreground')}>
                  {label}
                  {active===key&&<span className="absolute inset-x-2 bottom-0 h-0.5 rounded-full bg-primary"/>}
                </button>)}
              </div></div>
              <div className="flex flex-1 flex-col gap-5 p-3 md:p-4">
                {shown.map(c=><MarketTable key={c.key} card={c} updated={analysis?.cards.includes(c)?analysis.created_at:undefined} rows={oddsRows}/>)}
                {d&&history.length>0&&<HistoryTable key={active} data={d} tab={active}/>}
                {d?.technical==='LOADING'&&<p role="status" className="text-xs text-muted-foreground">İlk yarı, korner ve kart kayıtları kontrol ediliyor…</p>}
                {!visibleTabs.length&&(pending?<p role="status">Model verisi yükleniyor…</p>:<div role="alert" className="text-sm">
                  {error||archive.failed?'Analiz alınamadı.':'Bu maçta yeterli örnek veya doğrulanmış oran bulunamadı.'}
                  <button className="ml-2 underline" onClick={()=>{retry(n=>n+1);archive.retry(n=>n+1)}}><RefreshCw className="inline size-3"/> Tekrar dene</button></div>)}
              </div>
            </Panel>
            <Panel className="flex min-w-0 flex-col xl:col-span-5">
              <PanelHeader title="Oran değişimi · Maç sonucu" description="İlk gözlemden son doğrulanmış gözleme"/>
              <div className="flex flex-1 flex-col gap-4 p-4">
                <div role="group" aria-label="Oran geçmişi zaman aralığı" className="flex flex-wrap gap-1 rounded-md border bg-surface p-1 self-start">{[['6','6 saat'],['12','12 saat'],['24','24 saat'],['all','Tümü']].map(([key,label])=><button key={key} type="button" aria-pressed={historyRange===key} onClick={()=>setHistoryRange(key)} className={'rounded px-2 py-1.5 text-xs '+(historyRange===key?'bg-primary/10 text-primary':'text-muted-foreground')}>{label}</button>)}</div>
                <ConsensusHistory key={fixture.id} rows={oddsRows} range={historyRange}/>
                <p className="text-xs text-muted-foreground">Model oranı, piyasa hareketi değildir. Zaman aralığı son gözleme göredir. Kesin açılış/kapanış verisi bağlı değil.</p>
              </div>
            </Panel>
          </div>
          <Panel>
            <PanelHeader title="İstatistiksel değerlendirme" action={<StatusPill tone="neutral">Deneysel</StatusPill>}/>
            <div className="grid gap-3 p-4 md:grid-cols-2 xl:grid-cols-3">
              <Block title="Model · piyasa karşılaştırması">{(()=>{const p=selected?probabilities(selected):null;const q=selected?marketSnapshot(oddsRows,selected.key,selected.labels):null;return p&&q?.normalized?<><span className="font-mono text-2xl">{fmt(p.reduce((sum,v,i)=>sum+Math.abs(v-q.normalized![i]),0)/2*100,1)} puan</span><p className="text-xs text-muted-foreground">Toplam olasılık farkının yarısı. Aynı pazarın normalize edilmiş konsensüs oranları ile kayıtlı model karşılaştırılır; başarı veya kâr tahmini değildir.</p></>:<><span className="font-mono text-2xl">—</span><p className="text-xs text-muted-foreground">{p?'Piyasa oranları eksik.':pending?'Model verisi yükleniyor…':'Eşleşen model çıktısı yok.'}</p></>})()}</Block>
              <Block title="Geçmiş örnek sayısı"><span className="font-mono text-2xl">{history.length?history[0].stats.map(m=>m?.n??0).join(' / '):shown[0]?.samples.join(' / ')||'—'}</span><p className="text-xs text-muted-foreground">{shown.length>1?'Birden fazla pazar var; örnek sayıları her tablonun başlığında ayrı gösterilir.':'Seçili pazar · Ev / Dep. Her pazarın kendi örnek sayısı kullanılır.'}</p></Block>
              <Block title="Veri yeterliliği">
                {cards.length>0?<><div className="h-2 overflow-hidden rounded-full bg-muted"><div className="h-full bg-primary" style={{width:available.length/cards.length*100+'%'}}/></div><p className="text-xs">{cards.filter(c=>probabilities(c)).length} model pazarı · {cards.filter(c=>marketSnapshot(oddsRows,c.key,c.labels)?.current.some(v=>v!==null)).length} pazarda piyasa oranı</p><p className="text-xs text-muted-foreground">Bu sayılar veri kapsamını gösterir.</p></>:<p className="text-sm text-muted-foreground">Veri yok</p>}
              </Block>
              <Block title="Karşılıklı maç geçmişi">{d?.meetings?.length?d.meetings.map((r,i)=><p key={i} className="border-b py-2 text-sm">{r.day} · {r.home} {r.score.join(' – ')} {r.away}</p>):<p className="text-sm text-muted-foreground">{archive.failed?'Geçmiş alınamadı.':d && d.state!=='EXPANDING'?'Bu arşivde önceki karşılaşma bulunamadı.':'Geçmiş taranıyor…'}</p>}</Block>
              <Block title="Olasılık belirsizliği" className="xl:col-span-2"><Empty title="Güven aralığı hesaplanmadı" description="Model için doğrulanmış belirsizlik tahmini mevcut değil. Varsayımsal aralık gösterilmez."/></Block>
            </div>
          </Panel>
          <p className="break-words text-xs text-muted-foreground">Model sürümü: {analysis?.model_version??'—'} · Kayıt: {stamp(analysis?.created_at)} · Tahmin arşivi: {analysis?.original_manifest??'—'} · Güncel profil: {data?.manifest??'—'}</p>
        </>}
    </main>
  </div>
}
