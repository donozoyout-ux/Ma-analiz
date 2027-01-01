'use client'
import { useEffect, useRef, useState } from 'react'
import { QuickMarkets, type QuickMarket } from './quick-markets'
import { Wizard, RecordSummary, percent } from './coupon-wizard'
import { needsStats, chance, type Final } from '@/lib/virtual-wallet'
import { PageHeader, Panel, PanelHeader } from '@/components/ds/panel'
import { dayKey, read } from '@/lib/data'
import { watchFixtureOdds } from '@/lib/fixture-odds'
import { markets, marketGroups, marketKeys, type Fixture, type Publication } from '@/lib/paper-coupon'
import { addCredit, funded, addTicket, availableFixtures, balance, chronologicalExample, decimalOdds, emptyWallet, estimate, makePick, moneyInput, readWallet, settleWallet, type Pick, type Wallet } from '@/lib/virtual-wallet'

const key='mac-analisti-virtual-wallet-v1'
const tl=new Intl.NumberFormat('tr-TR',{style:'currency',currency:'TRY'})
const fmt=new Intl.NumberFormat('tr-TR',{minimumFractionDigits:2,maximumFractionDigits:4})
const dateFmt=(ms:number)=>new Date(ms).toLocaleString('tr-TR',{timeZone:'Europe/Istanbul'})
const money=(cents:number)=>tl.format(cents/100)
const names:Record<string,string>={'nl.1':'Eredivisie','en.2':'Championship','uefa.ecl':'Konferans Ligi','uefa.el':'Avrupa Ligi','uefa.cl':'Şampiyonlar Ligi','en.pl':'Premier League','de.bl1':'Bundesliga','it.1':'Serie A','es.1':'La Liga','fr.1':'Ligue 1','be.1':'Pro League','pt.1':'Primeira Liga','en.3':'League One','en.4':'League Two','de.2':'2. Bundesliga','sco.1':'İskoçya Premiership','gr.1':'Super League',
'at.1':'Avusturya Bundesliga','cz.1':'Çekya 1. Lig','dk.1':'Danimarka Superliga','fi.1':'Finlandiya Veikkausliiga','pl.1':'Polonya Ekstraklasa','ro.1':'Romanya Superliga','sk.1':'Slovakya Super Liga','se.1':'İsveç Allsvenskan','ch.1':'İsviçre Super League','no.1':'Norveç Eliteserien','bg.1':'Bulgaristan Parva Liga',
'it.2':'Serie B','fr.2':'Ligue 2','nl.2':'Eerste Divisie','pt.2':'Liga Portugal 2','es.2':'Segunda División','tr.2':'Türkiye 1. Lig','sco.2':'İskoçya Championship'}
const button='rounded-lg border px-3 py-2 text-sm font-medium hover:bg-muted disabled:opacity-50 aria-pressed:border-primary aria-pressed:bg-primary/10'
const input='min-w-0 w-full rounded-lg border bg-background px-3 py-2 text-sm'
type Market=keyof typeof markets
type Edit={f:Fixture;market:Market;index:number;value:string}
type PredResponse={predictions:Publication[];status:string;storage?:string;publishable?:boolean}

export default function VirtualCoupon(){
  const [offset,setOffset]=useState(0)
  const initialDay=useRef(true)
  const [now,setNow]=useState(0)
  const [attempt,setAttempt]=useState(0)
  const [fixtures,setFixtures]=useState<Fixture[]|null>(null)
  const [failed,setFailed]=useState(false)
  const [refresh,setRefresh]=useState('')
  const [manual,setManual]=useState(false)
  const day=dayKey(offset)
  const [preds,setPreds]=useState<Publication[]>([])
  const [wallet,setWallet]=useState<Wallet>(emptyWallet)
  const [ready,setReady]=useState(false)
  const [notice,setNotice]=useState('')
  const [creditNotice,setCreditNotice]=useState('')
  const [starting,setStarting]=useState('')
  const [stake,setStake]=useState('')
  const [selected,setSelected]=useState<Pick[]>([])
  const [editor,setEditor]=useState<Edit|null>(null)
  const [search,setSearch]=useState('')
  const [league,setLeague]=useState('all')
  const [filter,setFilter]=useState<Market|'all'>('all')
  const [quick,setQuick]=useState<QuickMarket|null>(null)
  const market=filter==='all'?'1X2':filter
  function selectMarket(key:Market|'all',choice:QuickMarket|null){
    setFilter(key)
    setQuick(choice)
    setEditor(null)
  }
  useEffect(()=>{
    function loadWallet(){
      try{const w=readWallet(localStorage.getItem(key));if(!w)throw Error()
        setWallet(w);setReady(true)
      }catch{setReady(false);setNotice('Yerel bakiye okunamadı. Mevcut kayıt değiştirilmedi.')}
    }
    loadWallet()
    const handler=(e:StorageEvent)=>{if(e.key===key)loadWallet()}
    const timer=window.setInterval(()=>setNow(Date.now()),1000)
    setNow(Date.now())
    window.addEventListener('storage',handler)
    return()=>{clearInterval(timer);window.removeEventListener('storage',handler)}
  },[])
  useEffect(()=>{
    let active=true
    setFailed(false);setRefresh('LOADING')
    let hadData=false
    const stop=watchFixtureOdds<Fixture>(day,r=>{
      hadData=true
      setFailed(false);setRefresh(r.odds_refresh??'IDLE')
      const listed=r.matches.filter(f=>f.date===day)
      if(initialDay.current){
        initialDay.current=false
        if(day===dayKey()&&!availableFixtures(listed,Date.now()).length){setOffset(1);return}
      }
      setFixtures(listed)
    },()=>{
      if(!active)return
      setRefresh('ERROR')
      if(!hadData)read<{matches:Fixture[]}>('fixtures/daily?day='+day)
        .then(r=>{if(active&&!hadData)setFixtures(r.matches.filter(f=>f.date===day))})
        .catch(()=>{if(active&&!hadData)setFailed(true)})
    })
    return()=>{active=false;stop()}
  },[day,attempt])
  useEffect(()=>{
    setFixtures(null);setLeague('all');setSelected([]);setEditor(null);setNotice('')
  },[day])
  useEffect(()=>{
    let active=true
    const refreshPredictions=()=>read<PredResponse>('v6/daily/predictions?recent=true')
      .then(p=>{if(active)setPreds(p.status==='EXPERIMENTAL'&&p.storage==='R2_VERIFIED'&&p.publishable===false&&Array.isArray(p.predictions)?p.predictions:[])})
      .catch(()=>{if(active)setPreds([])})
    void refreshPredictions()
    const timer=window.setInterval(refreshPredictions,65000)
    return()=>{active=false;clearInterval(timer)}
  },[attempt])
  function changeWallet(fn:(w:Wallet)=>Wallet|null){
    if(!ready)return false
    try{
      const w=readWallet(localStorage.getItem(key))
      if(!w)throw Error()
      const next=fn(w)
      if(!next)return false
      if(next===w){setWallet(prev=>JSON.stringify(prev)===JSON.stringify(w)?prev:w);return true}
      localStorage.setItem(key,JSON.stringify(next));setWallet(next);return true
    }catch{setReady(false);setNotice('Yerel depolama hatası. İşlem kaydedilmedi.');return false}
  }
  useEffect(()=>{
    if(!ready||!wallet.tickets.length)return
    let active=true
    async function check(){
      const stamp=Date.now()
      const pending=wallet.tickets.flatMap(t=>t.picks).filter(p=>!p.outcome&&p.kickoff+10800000<=stamp
        &&stamp-p.kickoff<15*86400000&&Object.hasOwn(names,p.league))
      const finals:Final[]=[]
      for(const p of new Map(pending.map(p=>[p.id,p])).values()){
        if(!active)return
        const date=new Date(p.kickoff).toLocaleDateString('sv-SE',{timeZone:'Europe/Istanbul'})
        try{
          const item=await read<Final>('local-archive/'+encodeURIComponent(p.id)+'/coupon-final?day='+date+'&league='+encodeURIComponent(p.league)+(pending.some(x=>x.id===p.id&&needsStats(x.market))?'&technical=1':''))
          if(item?.id===p.id)finals.push(item)
        }catch{/* Retry later. Never infer results from a missing response. */}
      }
      if(active&&settleWallet(wallet,preds,stamp,finals)!==wallet)changeWallet(w=>settleWallet(w,preds,stamp,finals))
    }
    void check()
    const timer=window.setInterval(check,300000)
    return()=>{active=false;window.clearInterval(timer)}
  },[ready,preds,wallet])
  const rows=availableFixtures(fixtures??[],now)
  const leagues=[...new Set(rows.map(f=>f.league_id))]
  const visible=rows.filter(f=>(league==='all'||f.league_id===league)&&
    (f.home_team+' '+f.away_team).toLocaleLowerCase('tr-TR').includes(search.trim().toLocaleLowerCase('tr-TR')))
  const validSelected=selected.filter(p=>rows.some(f=>f.id===p.id&&f.home_team===p.home&&f.away_team===p.away
    &&f.league_id===p.league&&Date.parse(f.kickoff_time??f.kickoff_utc??'')===p.kickoff))
  const stale=selected.length!==validSelected.length||validSelected.some(p=>{
    if(p.source==='manual')return false
    const f=rows.find(f=>f.id===p.id)
    const latest=f&&makePick(f,p.market,p.index,now)
    return !latest||latest.odds!==p.odds||refresh==='ERROR'
  })
  const cents=moneyInput(stake), calculation=cents===null||stale?null:estimate(validSelected,cents,now)
  const total=stale?null:estimate(validSelected,1,now)?.totalOdds
  const example=chronologicalExample(visible,now)
  const coverage=visible.filter(f=>markets[market].options.every((_,i)=>quick&&quick.index!==i||makePick(f,market,i,now))).length
  const remaining=balance(wallet)
  const locked=wallet.tickets.filter(t=>t.result==='pending').reduce((sum,t)=>sum+t.stake,0)
  function choose(p:Pick){
    setSelected(prev=>[...prev.filter(s=>s.id!==p.id&&s.kickoff>now),p].slice(0,5))
    setEditor(null);setNotice('')
  }
  function credit(){
    const amount=moneyInput(starting)
    if(amount===null)return
    if(changeWallet(w=>addCredit(w,amount))){
      setStarting('')
      setCreditNotice(money(amount)+' sanal bakiye eklendi.')
    }else setCreditNotice('Sanal bakiye eklenemedi. Tarayıcı depolamasını ve kayıt sınırını kontrol edin.')
  }
  function save(){
    const stamp=Date.now()
    if(stale||cents===null||!estimate(validSelected,cents,stamp))return
    // Recheck identity, eligibility and observed odds at commit time.
    const fresh=availableFixtures(fixtures??[],stamp)
    const picks=validSelected.map(p=>{
      const f=fresh.find(f=>f.id===p.id)
      if(!f)return null
      const check=makePick(f,p.market,p.index,stamp,p.source==='manual'?String(p.odds):undefined)
      return check&&check.odds===p.odds?{...check,model:p.model}:null
    })
    if(picks.some(p=>p===null)){setNotice('Maç veya oran değişti; seçimleri yenileyin.');return}
    const ok=changeWallet(w=>addTicket(w,{id:crypto.randomUUID(),createdAt:stamp,stake:cents,picks:picks as Pick[],result:'pending'}))
    if(ok){setSelected([]);setStake('');setNotice('Sanal kupon kaydedildi; tutar sanal bakiyeden düşüldü.')}
    else setNotice('Bakiye, kayıt sınırı veya yerel depolama nedeniyle kupon kaydedilemedi.')
  }
  return <div className="flex flex-col gap-5">
    <PageHeader eyebrow="Sanal TL · Yerel simülasyon" title="Kupon simülasyonu" description="Maçları ve oranları seçerek varsayımsal sonuçları hesaplayın. Sanal TL gerçek para değildir; satın alma, yatırma veya çekme yoktur."/>
    <div className="grid gap-3 sm:grid-cols-3">
      {[['Kullanılabilir sanal bakiye',remaining],['Bekleyen kupon tutarı',locked],['Sonuçlanmış net değişim',remaining+locked-funded(wallet)]].map(([label,value])=><Panel key={label} className="p-4"><p className="text-xs text-muted-foreground">{label}</p><p className="mt-1 text-2xl font-semibold tabular-nums">{money(Number(value))}</p></Panel>)}
    </div>
    {ready ? <Panel className="p-4">
      <form className="flex flex-wrap items-end gap-3" onSubmit={event=>{event.preventDefault();credit()}}>
        <label className="flex min-w-0 flex-1 flex-col gap-1 text-sm font-medium">
          {wallet.initial ? 'Eklenecek sanal TL' : 'Başlangıç sanal TL bakiyesi'}
          <input className={input} inputMode="decimal" placeholder="Örn. 1000" value={starting}
            onChange={e=>{setStarting(e.target.value);setCreditNotice('')}} />
        </label>
        <button className={button} type="submit" disabled={moneyInput(starting)===null}>
          {wallet.initial ? 'Sanal bakiye ekle' : 'Sanal bakiye oluştur'}
        </button>
      </form>
      <p className="mt-2 text-xs text-muted-foreground">Toplam eklenen {money(funded(wallet))} · Yalnızca bu tarayıcıda saklanır.</p>
      <p role="status" className="text-sm">{starting && moneyInput(starting)===null
        ? '0,01 ile 1.000.000 arasında bir tutar girin. Binlik ayırıcı kullanmayın.' : creditNotice}</p>
    </Panel> : <p role="status">{notice || 'Sanal bakiye okunuyor…'}</p>}
    <div className="flex flex-wrap items-center gap-2">
      {[0,1].map(n=><button className={button} key={n} aria-pressed={offset===n} onClick={()=>{initialDay.current=false;setOffset(n)}}>{n===0?'Bugün':'Yarın'}</button>)}
      <button className={button} onClick={()=>setAttempt(n=>n+1)}>Veriyi yenile</button>
      <button className={button} disabled={!example.length||manual||market!=='1X2'||(quick!==null&&quick.index!==0)||refresh==='ERROR'} onClick={()=>{setSelected(example);setEditor(null);setNotice("Oranı bulunan ilk iki maçla MS 1 hesaplama örneği oluşturuldu.")}}>Otomatik hesaplama örneği</button>
      <button className={button} aria-pressed={manual} onClick={()=>{setEditor(null);setManual(v=>!v)}}>{manual?'Piyasa oranlarını kullan':'Kendi oranımı gir'}</button>
    </div>
    <Wizard market={filter} quick={quick} onMarket={selectMarket} key={day} day={day} names={names} fixtures={fixtures} stake={stake} setStake={setStake} blocked={refresh==='ERROR'||failed} apply={picks=>{
      setManual(false);setEditor(null);setSelected(picks);setNotice('')
      document.getElementById('virtual-draft')?.scrollIntoView({block:'start'})
    }}/>
    <div className="grid items-start gap-4 lg:grid-cols-[minmax(0,2fr)_minmax(0,1fr)]">
      <Panel>
        <PanelHeader title="Maç ve oran listesi" description={manual?'Elle giriş açık. Gördüğünüz bir oranı seçiminize yazabilirsiniz.':'Bzzoiro piyasa ortalamaları · Maç öncesi veriler. İddaa.com’a özel oranlar bağlı değil.'}/>
        {fixtures!==null&&<div role="status" className="flex flex-wrap items-center justify-between gap-2 border-b px-4 py-3 text-xs">
          <span className="font-medium">{markets[market].label} · {coverage}/{visible.length} maçta {quick?'seçilen oran':'tüm oranlar'}</span>
          <span className="text-muted-foreground">{!markets[market].fields.length?'Bu pazar için elle oran girilebilir.':refresh==='LOADING'?'Piyasa oranları yükleniyor…':refresh==='ERROR'?'Oranlar yenilenemedi. Tekrar deneyin.':refresh==='PAUSED'?'Kaynak sorguları duraklatıldı.':coverage<visible.length?'Eksik oranlar elle girilebilir.':'Saatler TSİ'}</span>
        </div>}
        <div className="grid gap-2 border-b p-4 sm:grid-cols-3">
          <input aria-label="Takım ara" placeholder="Takım ara" className={input} value={search} onChange={e=>setSearch(e.target.value)}/>
          <select aria-label="Lig süz" className={input} value={league} onChange={e=>setLeague(e.target.value)}><option value="all">Tüm ligler</option>{leagues.map(l=><option key={l} value={l}>{names[l]??l}</option>)}</select>
          <select aria-label="Pazar seç" className={input} value={market} onChange={e=>selectMarket(e.target.value as Market,null)}>{marketGroups.map(group=><optgroup key={group} label={group}>{marketKeys.filter(k=>markets[k].group===group).map(k=><option key={k} value={k}>{markets[k].label}</option>)}</optgroup>)}</select>
        </div>
        <div className="border-b p-4"><QuickMarkets value={quick} change={choice=>selectMarket(choice?.market??'all',choice)}/></div>
        {failed?<p role="alert" className="p-4 text-sm">Maç verisi okunamadı.</p>:fixtures===null?<p role="status" className="p-4 text-sm">Maçlar yükleniyor…</p>:!visible.length?<p className="p-4 text-sm text-muted-foreground">Filtreye uygun başlamamış maç kaydı yok. Yarın sekmesini de kontrol edebilirsiniz.</p>:visible.map(f=>{
          const picked=validSelected.find(p=>p.id===f.id)
          const disabled=validSelected.length>=5&&!picked
          const spec=markets[market]
          const polled=spec.options.some((_,i)=>(!quick||quick.index===i)&&makePick(f,market,i,now))?f.odds_summary?.latest.provider_last_polled_at:null
          return <article data-fixture={f.id} key={f.id} className="border-b p-4 last:border-0">
            <p className="text-xs text-muted-foreground">{names[f.league_id]??f.league_id} · {dateFmt(Date.parse(f.kickoff_time??f.kickoff_utc??''))}</p>
            <h3 className="my-1 font-semibold">{f.home_team} – {f.away_team}</h3>
            {polled&&<p className="mb-2 text-xs text-muted-foreground">Bzzoiro · Son kontrol {dateFmt(Date.parse(polled))}</p>}
            {market==='SCORE'?<select className={input} aria-label={f.home_team+' – '+f.away_team+' doğru skor'} disabled={disabled}
              value={editor?.f.id===f.id?editor.index:''} onChange={e=>setEditor(e.target.value===''?null:{f,market,index:Number(e.target.value),value:''})}>
              <option value="">Skor seçin</option>{spec.options.map((o,i)=><option key={o} value={i}>{o}</option>)}
            </select>:<div className="grid gap-2" style={{gridTemplateColumns:'repeat('+(quick?1:spec.options.length)+',minmax(0,1fr))'}}>
              {spec.options.map((option,index)=>{
                if(quick&&index!==quick.index)return null
                const p=makePick(f,market,index,now)
                return <button key={index} disabled={disabled} className={button+' flex flex-col items-center gap-1'} aria-label={f.home_team+' '+f.away_team+' '+spec.label+' '+option}
                  aria-pressed={picked?.market===market&&picked.index===index}
                  onClick={()=>p&&!manual&&refresh!=='ERROR'?choose(p):setEditor({f,market,index,value:''})}>
                  <span className="text-xs text-muted-foreground">{option}</span><span className="font-semibold">{p?fmt.format(p.odds):'—'}</span>
                  <span className="text-[10px] text-muted-foreground">{manual||refresh==='ERROR'?'Elle gir':p?'Piyasa':refresh==='LOADING'&&spec.fields.length?'Bekleniyor':'Elle gir'}</span>
                </button>
              })}
            </div>}
            {editor?.f.id===f.id&&<form className="mt-3 flex flex-wrap items-end gap-2" onSubmit={e=>{e.preventDefault();const p=makePick(f,editor.market,editor.index,Date.now(),editor.value);if(p)choose(p)}}>
              <label className="flex flex-1 flex-col gap-1 text-xs">Senaryo oranı · {markets[editor.market].options[editor.index]}
                <input aria-label="Senaryo oranı" className={input} inputMode="decimal" placeholder="Örn. 1,80" value={editor.value} onChange={e=>setEditor({...editor,value:e.target.value})}/>
              </label><button className={button} disabled={decimalOdds(editor.value)===null||disabled}>Seç</button><button type="button" className={button} onClick={()=>setEditor(null)}>Vazgeç</button>
            </form>}
          </article>
        })}
      </Panel>
      <Panel id="virtual-draft" className="scroll-mt-20 lg:sticky lg:top-4">
        <PanelHeader title="Sanal kupon" description="1–5 farklı maç · maç başına tek seçim"/>
        <div className="space-y-3 p-4">
          {stale&&<p className="text-sm font-medium" role="alert">Maç veya oran değişti. Güncel oranı tekrar seçin ya da kuponu temizleyin.</p>}
          {!validSelected.length&&<p className="text-sm text-muted-foreground">Listeden seçim ekleyin.</p>}
          {validSelected.map(p=><div className="rounded-lg border p-3 text-sm" key={p.id}>
            <div className="flex items-start justify-between gap-2"><p className="font-medium">{p.home} – {p.away}</p><button className="text-xs underline" onClick={()=>setSelected(old=>old.filter(s=>s.id!==p.id))}>Kaldır</button></div>
            <p>{markets[p.market].label} · {markets[p.market].options[p.index]} · <strong>{fmt.format(p.odds)}</strong></p>
            <p className="text-xs text-muted-foreground">{p.source==='manual'?'Kullanıcı senaryosu':'Bzzoiro · Alındı '+dateFmt(Date.parse(p.observedAt!))}</p>
          </div>)}
          <label className="flex flex-col gap-1 text-sm font-medium">Kupon tutarı (sanal TL)<input className={input} inputMode="decimal" placeholder="Örn. 100" value={stake} onChange={e=>setStake(e.target.value)}/></label>
          <dl className="space-y-2 rounded-lg border bg-muted/30 p-3 text-sm">
            <div className="flex justify-between"><dt>Toplam oran</dt><dd className="font-semibold">{total?fmt.format(total):'—'}</dd></div>
            {!stale&&chance(validSelected)!==null&&<div className="flex justify-between"><dt>{validSelected.some(p=>p.model?.historical)?'Birleşik gösterge':'Model tahmini'}</dt><dd>{percent(chance(validSelected))}</dd></div>}
            <div className="flex justify-between"><dt>Tümü tutarsa sanal dönüş</dt><dd className="font-semibold">{calculation?money(calculation.gross):'—'}</dd></div>
            <div className="flex justify-between"><dt>Tümü tutarsa net fark</dt><dd>{calculation?money(calculation.net):'—'}</dd></div>
            <div className="flex justify-between"><dt>Tutmazsa sanal kayıp</dt><dd>{calculation?money(-cents!):'—'}</dd></div>
          </dl>
          {cents!==null&&cents>remaining&&<p className="text-xs text-muted-foreground">Sanal bakiye yetersiz. Sayfanın üstünden sanal bakiye ekleyebilirsiniz.</p>}
          <div className="flex flex-wrap gap-2"><button className="rounded-lg bg-primary px-4 py-2 text-sm font-semibold text-primary-foreground disabled:opacity-40" disabled={!ready||!calculation||cents===null||cents>remaining||wallet.tickets.length>=50} onClick={save}>Sanal kuponu kaydet</button><button className={button} onClick={()=>{setSelected([]);setEditor(null)}}>Temizle</button></div>
          <p className="text-xs text-muted-foreground">Hesap vergi ve gerçek bahis kurallarını içermez. Oran gözlemleri güncel İddaa teklifi değildir. İmzalı değerlendirme veya kimliği eşleşen Bzzoiro maç sonu skoru gerekir. Devre ve teknik pazarlar için doğrulanmış ilgili istatistik gerekir. Eksik sonuçlar beklemede kalır.</p>
        </div>
      </Panel>
    </div>
    {notice&&<p role="status" className="rounded-lg border p-3 text-sm">{notice}</p>}
    {ready&&<RecordSummary wallet={wallet}/>}
    <Panel><PanelHeader title="Sanal kupon geçmişi" description="Bu tarayıcıda en fazla 50 kupon. Sayfa açıkken kontrol edilir. Ek skor kontrolü son 14 günü kapsar. Sonuç yoksa bekler."/>
      {!wallet.tickets.length?<p className="p-4 text-sm text-muted-foreground">Henüz kayıt yok.</p>:wallet.tickets.map(t=>{
        const e=estimate(t.picks,t.stake,t.createdAt)
        return <article key={t.id} className="border-b p-4 last:border-0">
          <div className="flex flex-wrap justify-between gap-2"><h3 className="font-semibold">{dateFmt(t.createdAt)} · {t.picks.length} maç</h3><span className="rounded border px-2 py-1 text-xs">{t.result==='won'?'Tuttu':t.result==='lost'?'Tutmadı':'Sonuç bekleniyor'}</span></div>
          <p className="mt-2 text-sm">Tutar {money(t.stake)} · Toplam oran {e?fmt.format(e.totalOdds):'—'} · Olası dönüş {e?money(e.gross):'—'}</p>
          {chance(t.picks)!==null&&<p className="text-xs">Kayıt anındaki model tahmini {percent(chance(t.picks))}</p>}
          {t.picks.map(p=><p key={p.id} className="mt-1 text-xs text-muted-foreground">{p.home} – {p.away} · {markets[p.market].label} {markets[p.market].options[p.index]} · {fmt.format(p.odds)} ({p.source==='manual'?'Elle girildi':'Piyasa gözlemi'}) {p.model&&(p.model.historical?'Geçmiş sıklık ':'Simülasyon ')+percent(p.model.probability)} · <b>{p.outcome==='won'?'Tuttu':p.outcome==='lost'?'Tutmadı':t.result==='pending'?'Bekliyor':'Sonuç kaydı yok'}</b> {p.proof==='R2'?'· R2':p.proof==='BZZOIRO_FINAL'?'· Bzzoiro':''}</p>)}
        </article>
      })}
    </Panel>
  </div>
}
