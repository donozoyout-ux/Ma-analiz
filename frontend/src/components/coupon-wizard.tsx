'use client'
import {useEffect,useMemo,useState} from 'react'
import {markets,type Fixture} from '@/lib/paper-coupon'
import {accuracy, chance,combine,estimate,moneyInput,ratedRows,type Pick,type Projection,type Wallet} from '@/lib/virtual-wallet'
import {Panel} from '@/components/ds/panel'

export const percent=(n:number|null)=>n===null?'—':n.toLocaleString('tr-TR',{style:'percent',maximumFractionDigits:2})
const num=(n:number)=>n.toLocaleString('tr-TR',{maximumFractionDigits:4})
const time=(ms:number)=>new Date(ms).toLocaleTimeString('tr-TR',{timeZone:'Europe/Istanbul',hour:'2-digit',minute:'2-digit'})
const field='mt-1 w-full min-w-0 rounded-lg border bg-background p-2.5 text-sm text-foreground'
const btn='rounded-lg border px-2 py-2 text-xs font-medium hover:bg-muted aria-pressed:border-primary aria-pressed:bg-primary/10 aria-pressed:text-primary'
const sub='text-xs leading-relaxed text-muted-foreground'

export function RecordSummary({wallet}:{wallet:Wallet}){
  const list=wallet.tickets
  const legs=list.flatMap(t=>t.picks)
  return <Panel className="grid gap-3 p-4 sm:grid-cols-2">
    {[accuracy(list.map(t=>t.result)),accuracy(legs.map(p=>p.outcome??'pending'))].map((v,i)=><div key={i}>
      <div className="flex items-center justify-between gap-2"><b className="text-sm">{i?'Seçim isabeti':'Kupon tutturma oranı'}</b><strong className="text-xl tabular-nums text-primary">{percent(v.rate)}</strong></div>
      <p className={sub}>{v.won} tuttu · {v.lost} tutmadı · {v.pending} bekliyor</p>
    </div>)}
    <p className={sub+' sm:col-span-2'}>Bu tarayıcıdaki kayıtlar · Tutan / sonuçlanan. Bekleyenler sayılmaz. Aynı seçim farklı kuponlarda ayrı sayılır. Eski kuponların seçim sonuçları eksik olabilir.</p>
  </Panel>
}

export function Wizard({fixtures,day,stake,setStake,apply,names,blocked}:{fixtures:Fixture[]|null;day:string;stake:string;setStake:(s:string)=>void;apply:(p:Pick[])=>void;names:Record<string,string>;blocked:boolean}){
  const [models,setModels]=useState<Projection[]>([])
  const [status,setStatus]=useState('LOADING')
  const [retry,setRetry]=useState(0)
  const [league,setLeague]=useState('all')
  const [daily,setDaily]=useState(false)
  const [target,setTarget]=useState(3)
  const [count,setCount]=useState(0)
  const [start,setStart]=useState('00:00')
  const [end,setEnd]=useState('23:59')
  const [market,setMarket]=useState('all')
  const [now,setNow]=useState(0)
  useEffect(()=>{
    let active=true,timer:number|undefined,n=0
    const abort=new AbortController()
    async function load(){
      try{
        const r=await fetch('/api/v1/coupon-models?day='+day,{cache:'no-store',signal:AbortSignal.any([abort.signal,AbortSignal.timeout(30000)])})
        if(!r.ok)throw Error()
        const data=await r.json()
        if(!active)return
        if(['LOADING','EXPANDING'].includes(data.state)&&n++<28){timer=window.setTimeout(load,4000);return}
        if(data.state!=='READY'||!Array.isArray(data.items))throw Error()
        setModels(data.items);setStatus('READY')
      }catch{if(active)setStatus('ERROR')}
    }
    setStatus('LOADING');setModels([]);setNow(Date.now())
    const tick=window.setInterval(()=>setNow(Date.now()),15000)
    void load()
    return()=>{active=false;abort.abort();window.clearTimeout(timer);window.clearInterval(tick)}
  },[day,retry])
  const all=useMemo(()=>ratedRows(fixtures??[],models,now).filter(g=>Object.hasOwn(names,g[0].league)),[fixtures,models,now,names])
  const leagues=[...new Set(all.map(g=>g[0].league))]
  const options=useMemo(()=>{
    const groups=all.map(g=>g.filter(p=>(league==='all'||p.league===league)&&(market==='all'||p.market===market)&&time(p.kickoff)>=start&&time(p.kickoff)<=end)).filter(g=>g.length)
    return (daily?[3.5]:[3,5,10,25]).map(goal=>({goal,picks:combine(groups,count,goal,daily)}))
  },[all,league,count,start,end,market,daily])
  const picks=options.find(o=>o.goal===(daily?3.5:target))!.picks
  const cents=moneyInput(stake)
  const calc=estimate(picks,cents??100,now)
  const waiting=status==='LOADING'||!fixtures
  return <section aria-label="Akıllı kupon sihirbazı" className="space-y-3">
    <div className="flex flex-wrap items-center justify-between gap-2"><h2 className="text-xl font-semibold">Akıllı Kupon Sihirbazı</h2><span className={sub}>{day} · TSİ · {all.length} uygun maç</span></div>
    <div className="grid gap-4 lg:grid-cols-[280px_minmax(0,1fr)]">
      <Panel className="space-y-4 p-4 text-xs font-medium">
        <h3 className="text-base font-semibold">Kupon kriterleri</h3>
        <label className="block">Lig veya turnuva<select className={field} value={league} onChange={e=>setLeague(e.target.value)}><option value="all">Verisi olan tüm ligler</option>{leagues.map(l=><option key={l} value={l}>{names[l]}</option>)}</select></label>
        <label className="block">Pazar<select className={field} value={market} onChange={e=>setMarket(e.target.value)}><option value="all">Tüm pazarlar</option>{(['1X2','OVER_2_5','BTTS'] as const).map(k=><option key={k} value={k}>{markets[k].label}</option>)}</select></label>
        <label className="block">Sihirbaz tutarı (sanal TL)<input inputMode="decimal" className={field} placeholder="Tutar girin" value={stake} onChange={e=>setStake(e.target.value)}/></label>
        <div className="grid grid-cols-4 gap-1">{[50,100,250,500].map(v=><button key={v} aria-pressed={cents===100*v} className={btn} onClick={()=>setStake(String(v))}>{v} ₺</button>)}</div>
        <label className="block">Maç sayısı<select className={field} value={count} onChange={e=>setCount(Number(e.target.value))}>{[0,1,2,3,4,5].map(n=><option key={n} value={n}>{n?n+' maç':'Otomatik · 1–5 maç'}</option>)}</select></label>
        <div className="grid grid-cols-2 gap-2"><label>Başlangıç<input type="time" className={field} value={start} onChange={e=>setStart(e.target.value)}/></label><label>Bitiş<input type="time" className={field} value={end} onChange={e=>setEnd(e.target.value)}/></label></div>
        <button className={btn} aria-pressed={daily} onClick={()=>setDaily(!daily)}>{daily?'3–4 aralığını kapat':'Günün kuponu · 3–4 oran'}</button>
        <button className={btn} onClick={()=>{setLeague('all');setRetry(v=>v+1)}}>Analizleri yenile</button>
      </Panel>
      <Panel className="overflow-hidden">
        <div className="border-b bg-gradient-to-r from-primary/10 to-transparent p-5"><h3 className="font-semibold">Sanal kupon önizlemesi</h3><p className={sub}>Aynı turnuvadan takım başına en az 5 maç ve gözlemlenmiş Bzzoiro oranı gerekir.</p></div>
        <div className="space-y-4 p-4">
          {waiting?'Arşiv ve fikstür kontrol ediliyor…':blocked||status==='ERROR'?'Güncel veri doğrulanamadı. Veriyi yenileyin.':!start||!end||start>end?'Aynı gün içinde geçerli bir saat aralığı seçin.':!calc&&daily?'Bu filtrelerde 3–4 aralığında uygun kupon bulunamadı.':!calc?'Bu filtrelerle yeterli maç ve oran yok. Başka bir saat veya maç sayısı deneyin.':<>
            <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">{[['Toplam oran',num(calc.totalOdds)],['Sanal tutar',cents?num(cents/100)+' ₺':'—'],['Olası dönüş',cents?num(calc.gross/100)+' ₺':'—'],['Model tahmini',percent(chance(picks))]].map(([title,v])=><div key={title}><p className={sub}>{title}</p><b className="text-lg tabular-nums text-primary">{v}</b></div>)}</div>
            {!daily&&<><h4 className="text-xs font-medium">Hedef oran · her kutu ayrı bir senaryo</h4>
            <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">{options.map(o=><button key={o.goal} className={btn} aria-pressed={target===o.goal} onClick={()=>setTarget(o.goal)}>{o.goal}×<strong className="block py-1 text-base">{percent(chance(o.picks))}</strong>{num(o.picks.reduce((a,p)=>a*p.odds,1))} oran</button>)}</div>
            </>}
            <p className={sub}>{daily?'Toplam oran 3 ile 4 arasında. ':Math.abs(calc.totalOdds/target-1)>.1?'Hedef aralığında kupon yok. Bulunan en yakın oran gösteriliyor. ':'Hedefe ±%10 aralığında bulunan yüksek olasılıklı senaryo. '}Her maç için 10.000 simülasyon kullanılır. Birleşik tahmin maçları bağımsız varsayar. Gerçekleşen başarı oranı aşağıdaki geçmişten hesaplanır.</p>
            {picks.map((p,i)=><div key={p.id} className="flex items-start justify-between gap-2 rounded-xl border border-l-4 border-l-primary bg-muted/20 p-3">
              <div className="min-w-0"><b className="text-sm">{i+1}. {p.home} – {p.away}</b><p className={sub}>{time(p.kickoff)} · {names[p.league]} · {p.model.sample.join(' / ')} maç</p>
              <p className="mt-2 text-sm">{markets[p.market].label} · {markets[p.market].options[p.index]} <strong className="text-primary"> {percent(p.model.probability)}</strong></p><p className={sub}>Son arşiv maçları {p.model.latest.join(' / ')}</p></div>
              <b className="shrink-0 font-mono">{num(p.odds)}</b>
            </div>)}
            <button className={btn} onClick={()=>{
              const text=['Maç Analisti · Sanal kupon · '+day,...picks.map(p=>time(p.kickoff)+' '+p.home+' – '+p.away+' · '+markets[p.market].label+' '+markets[p.market].options[p.index]+' · '+num(p.odds)),'Toplam oran '+num(calc.totalOdds)].join('\n')
              if(navigator.share)void navigator.share({text}).catch(()=>{})
              else window.prompt('Telegram için metni kopyala',text)
            }}>Kupon metnini paylaş</button>
            <button className="w-full rounded-lg bg-primary px-4 py-3 text-sm font-semibold text-primary-foreground disabled:opacity-50" disabled={!cents} onClick={()=>apply(picks)}>Sanal kupona aktar</button>
          </>}
        </div>
      </Panel>
    </div>
  </section>
}
