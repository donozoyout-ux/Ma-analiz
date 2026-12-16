'use client'
import { useEffect, useState } from 'react'
import { PageHeader, Panel, PanelHeader } from '@/components/ds/panel'
import { dayKey, read } from '@/lib/data'
import { markets, type Fixture, type Publication } from '@/lib/paper-coupon'
import { addTicket, availableFixtures, balance, chronologicalExample, decimalOdds, emptyWallet, estimate, makePick, moneyInput, readWallet, settleWallet, type Pick, type Wallet } from '@/lib/virtual-wallet'

const key='mac-analisti-virtual-wallet-v1'
const tl=new Intl.NumberFormat('tr-TR',{style:'currency',currency:'TRY'})
const fmt=new Intl.NumberFormat('tr-TR',{maximumFractionDigits:4})
const dateFmt=(ms:number)=>new Date(ms).toLocaleString('tr-TR',{timeZone:'Europe/Istanbul'})
const money=(cents:number)=>tl.format(cents/100)
const names:Record<string,string>={'uefa.ecl':'Konferans Ligi','uefa.el':'Avrupa Ligi','uefa.cl':'Şampiyonlar Ligi','en.pl':'Premier League','de.bl1':'Bundesliga','it.1':'Serie A','es.1':'La Liga','fr.1':'Ligue 1','be.1':'Pro League'}
const button='rounded-lg border px-3 py-2 text-sm font-medium hover:bg-muted disabled:opacity-50 aria-pressed:border-primary aria-pressed:bg-primary/10'
const input='min-w-0 w-full rounded-lg border bg-background px-3 py-2 text-sm'
type Market=keyof typeof markets
type Edit={f:Fixture;market:Market;index:number;value:string}
type PredResponse={predictions:Publication[];status:string;storage?:string;publishable?:boolean}

export default function VirtualCoupon(){
  const [offset,setOffset]=useState(0)
  const [now,setNow]=useState(0)
  const [attempt,setAttempt]=useState(0)
  const [fixtures,setFixtures]=useState<Fixture[]|null>(null)
  const [failed,setFailed]=useState(false)
  const [preds,setPreds]=useState<Publication[]>([])
  const [wallet,setWallet]=useState<Wallet>(emptyWallet)
  const [ready,setReady]=useState(false)
  const [notice,setNotice]=useState('')
  const [starting,setStarting]=useState('')
  const [stake,setStake]=useState('')
  const [selected,setSelected]=useState<Pick[]>([])
  const [editor,setEditor]=useState<Edit|null>(null)
  const [search,setSearch]=useState('')
  const [league,setLeague]=useState('all')
  const [market,setMarket]=useState<Market>('1X2')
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
    const day=dayKey(offset)
    setFixtures(null);setFailed(false);setLeague('all');setSelected([]);setEditor(null)
    read<{matches:Fixture[]}>('fixtures/daily?day='+day+'&odds=true')
      .catch(()=>read<{matches:Fixture[]}>('fixtures/daily?day='+day))
      .then(r=>{if(active)setFixtures(r.matches.filter(f=>f.date===day))})
      .catch(()=>{if(active)setFailed(true)})
    return()=>{active=false}
  },[offset,attempt])
  useEffect(()=>{
    let active=true
    const refresh=()=>read<PredResponse>('v6/daily/predictions?recent=true')
      .then(p=>{if(active)setPreds(p.status==='EXPERIMENTAL'&&p.storage==='R2_VERIFIED'&&p.publishable===false&&Array.isArray(p.predictions)?p.predictions:[])})
      .catch(()=>{if(active)setPreds([])})
    void refresh()
    const timer=window.setInterval(refresh,65000)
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
    if(!ready||!preds.length||!wallet.tickets.some(t=>t.result==='pending'))return
    const next=settleWallet(wallet,preds,Date.now())
    if(next!==wallet)changeWallet(w=>settleWallet(w,preds,Date.now()))
    // changeWallet reads the latest local snapshot; never replay a credit.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  },[ready,preds,wallet,now])
  const rows=availableFixtures(fixtures??[],now)
  const leagues=[...new Set(rows.map(f=>f.league_id))]
  const visible=rows.filter(f=>(league==='all'||f.league_id===league)&&
    (f.home_team+' '+f.away_team).toLocaleLowerCase('tr-TR').includes(search.trim().toLocaleLowerCase('tr-TR')))
  const validSelected=selected.filter(p=>rows.some(f=>f.id===p.id&&f.home_team===p.home&&f.away_team===p.away
    &&f.league_id===p.league&&Date.parse(f.kickoff_time??f.kickoff_utc??'')===p.kickoff))
  const cents=moneyInput(stake), calculation=cents===null?null:estimate(validSelected,cents,now)
  const example=chronologicalExample(fixtures??[],now)
  const remaining=balance(wallet)
  const locked=wallet.tickets.filter(t=>t.result==='pending').reduce((sum,t)=>sum+t.stake,0)
  function choose(p:Pick){
    setSelected(prev=>[...prev.filter(s=>s.id!==p.id&&s.kickoff>now),p].slice(0,5))
    setEditor(null);setNotice('')
  }
  function start(){
    const amount=moneyInput(starting)
    if(amount===null)return
    if(changeWallet(w=>w.initial===0&&!w.tickets.length?{initial:amount,tickets:[]}:null)){
      setStarting('');setNotice('Sanal başlangıç bakiyesi oluşturuldu.')
    }
  }
  function save(){
    const stamp=Date.now()
    if(cents===null||!estimate(validSelected,cents,stamp))return
    // Recheck identity, eligibility and observed odds at commit time.
    const fresh=availableFixtures(fixtures??[],stamp)
    const picks=validSelected.map(p=>{
      const f=fresh.find(f=>f.id===p.id)
      if(!f)return null
      const check=makePick(f,p.market,p.index,stamp,p.source==='manual'?String(p.odds):undefined)
      return check&&check.odds===p.odds&&check.observedAt===p.observedAt?check:null
    })
    if(picks.some(p=>p===null)){setNotice('Maç veya oran değişti; seçimleri yenileyin.');return}
    const ok=changeWallet(w=>addTicket(w,{id:crypto.randomUUID(),createdAt:stamp,stake:cents,picks:picks as Pick[],result:'pending'}))
    if(ok){setSelected([]);setStake('');setNotice('Sanal kupon kaydedildi; tutar sanal bakiyeden düşüldü.')}
    else setNotice('Bakiye, kayıt sınırı veya yerel depolama nedeniyle kupon kaydedilemedi.')
  }
  return <div className="flex flex-col gap-5">
    <PageHeader eyebrow="Sanal TL · Yerel simülasyon" title="Kupon simülasyonu" description="Maçları ve oranları seçerek varsayımsal sonuçları hesaplayın. Sanal TL gerçek para değildir; satın alma, yatırma veya çekme yoktur."/>
    <div className="grid gap-3 sm:grid-cols-3">
      {[['Kullanılabilir sanal bakiye',remaining],['Bekleyen kupon tutarı',locked],['Sonuçlanmış net değişim',remaining+locked-wallet.initial]].map(([label,value])=><Panel key={label} className="p-4"><p className="text-xs text-muted-foreground">{label}</p><p className="mt-1 text-2xl font-semibold tabular-nums">{money(Number(value))}</p></Panel>)}
    </div>
    {ready&&wallet.initial===0&&<Panel className="p-4"><div className="flex flex-wrap items-end gap-3">
      <label className="flex min-w-0 flex-1 flex-col gap-1 text-sm font-medium">Başlangıç sanal TL bakiyesi
        <input className={input} inputMode="decimal" placeholder="Örn. 1000" value={starting} onChange={e=>setStarting(e.target.value)}/>
      </label><button className={button} disabled={moneyInput(starting)===null} onClick={start}>Sanal bakiye oluştur</button>
    </div><p className="mt-2 text-xs text-muted-foreground">Yalnızca bu tarayıcıda bir kez tanımlanır; herhangi bir ödeme yapılmaz.</p></Panel>}
    <div className="flex flex-wrap items-center gap-2">
      {[0,1].map(n=><button className={button} key={n} aria-pressed={offset===n} onClick={()=>setOffset(n)}>{n===0?'Bugün':'Yarın'}</button>)}
      <button className={button} onClick={()=>setAttempt(n=>n+1)}>Veriyi yenile</button>
      <button className={button} disabled={!example.length} onClick={()=>{setSelected(example);setEditor(null);setNotice("İlk iki oranı bulunan maç için MS 1 hesaplama örneği seçildi; performans önerisi değildir.")}}>Otomatik hesaplama örneği</button>
      <span className="text-xs text-muted-foreground">İddaa.com otomatik oran akışı bağlı değil.</span>
    </div>
    <div className="grid items-start gap-4 lg:grid-cols-[minmax(0,2fr)_minmax(0,1fr)]">
      <Panel>
        <PanelHeader title="Maç ve oran listesi" description="Başlamamış maçlar. Kayıtlı piyasa gözlemi veya elle girilen senaryo oranı."/>
        <div className="grid gap-2 border-b p-4 sm:grid-cols-3">
          <input aria-label="Takım ara" placeholder="Takım ara" className={input} value={search} onChange={e=>setSearch(e.target.value)}/>
          <select aria-label="Lig süz" className={input} value={league} onChange={e=>setLeague(e.target.value)}><option value="all">Tüm ligler</option>{leagues.map(l=><option key={l} value={l}>{names[l]??l}</option>)}</select>
          <select aria-label="Pazar seç" className={input} value={market} onChange={e=>{setMarket(e.target.value as Market);setEditor(null)}}>{Object.entries(markets).map(([id,m])=><option key={id} value={id}>{m.label}</option>)}</select>
        </div>
        {failed?<p role="alert" className="p-4 text-sm">Maç verisi okunamadı.</p>:fixtures===null?<p role="status" className="p-4 text-sm">Maçlar yükleniyor…</p>:!visible.length?<p className="p-4 text-sm text-muted-foreground">Filtreye uygun başlamamış maç kaydı yok. Yarın sekmesini de kontrol edebilirsiniz.</p>:visible.map(f=>{
          const picked=validSelected.find(p=>p.id===f.id)
          const disabled=validSelected.length>=5&&!picked
          const spec=markets[market]
          return <article key={f.id} className="border-b p-4 last:border-0">
            <p className="text-xs text-muted-foreground">{names[f.league_id]??f.league_id} · {dateFmt(Date.parse(f.kickoff_time??f.kickoff_utc??''))}</p>
            <h3 className="my-1 font-semibold">{f.home_team} – {f.away_team}</h3>
            <div className="grid gap-2" style={{gridTemplateColumns:'repeat('+spec.options.length+',minmax(0,1fr))'}}>
              {spec.options.map((option,index)=>{
                const p=makePick(f,market,index,now)
                return <button key={index} disabled={disabled} className={button+' flex flex-col items-center gap-1'} aria-label={f.home_team+' '+f.away_team+' '+spec.label+' '+option}
                  aria-pressed={picked?.market===market&&picked.index===index}
                  onClick={()=>p?choose(p):setEditor({f,market,index,value:''})}>
                  <span className="text-xs text-muted-foreground">{option}</span><span className="font-semibold">{p?fmt.format(p.odds):'—'}</span>
                  <span className="text-[10px] text-muted-foreground">{p?'Gözlem':'Elle gir'}</span>
                </button>
              })}
            </div>
            {editor?.f.id===f.id&&<form className="mt-3 flex flex-wrap items-end gap-2" onSubmit={e=>{e.preventDefault();const p=makePick(f,editor.market,editor.index,Date.now(),editor.value);if(p)choose(p)}}>
              <label className="flex flex-1 flex-col gap-1 text-xs">Senaryo oranı · {markets[editor.market].options[editor.index]}
                <input aria-label="Senaryo oranı" className={input} inputMode="decimal" placeholder="Örn. 1,80" value={editor.value} onChange={e=>setEditor({...editor,value:e.target.value})}/>
              </label><button className={button} disabled={decimalOdds(editor.value)===null||disabled}>Seç</button><button type="button" className={button} onClick={()=>setEditor(null)}>Vazgeç</button>
            </form>}
          </article>
        })}
      </Panel>
      <Panel className="lg:sticky lg:top-4">
        <PanelHeader title="Sanal kupon" description="1–5 farklı maç · maç başına tek seçim"/>
        <div className="space-y-3 p-4">
          {!validSelected.length&&<p className="text-sm text-muted-foreground">Listeden seçim ekleyin.</p>}
          {validSelected.map(p=><div className="rounded-lg border p-3 text-sm" key={p.id}>
            <div className="flex items-start justify-between gap-2"><p className="font-medium">{p.home} – {p.away}</p><button className="text-xs underline" onClick={()=>setSelected(old=>old.filter(s=>s.id!==p.id))}>Kaldır</button></div>
            <p>{markets[p.market].label} · {markets[p.market].options[p.index]} · <strong>{fmt.format(p.odds)}</strong></p>
            <p className="text-xs text-muted-foreground">{p.source==='manual'?'Kullanıcı senaryosu':'Piyasa gözlemi · '+dateFmt(Date.parse(p.observedAt!))}</p>
          </div>)}
          <label className="flex flex-col gap-1 text-sm font-medium">Kupon tutarı (sanal TL)<input className={input} inputMode="decimal" placeholder="Örn. 100" value={stake} onChange={e=>setStake(e.target.value)}/></label>
          <dl className="space-y-2 rounded-lg border bg-muted/30 p-3 text-sm">
            <div className="flex justify-between"><dt>Toplam oran</dt><dd className="font-semibold">{calculation?fmt.format(calculation.totalOdds):'—'}</dd></div>
            <div className="flex justify-between"><dt>Tümü tutarsa sanal dönüş</dt><dd className="font-semibold">{calculation?money(calculation.gross):'—'}</dd></div>
            <div className="flex justify-between"><dt>Tümü tutarsa net fark</dt><dd>{calculation?money(calculation.net):'—'}</dd></div>
            <div className="flex justify-between"><dt>Tutmazsa sanal kayıp</dt><dd>{calculation?money(-cents!):'—'}</dd></div>
          </dl>
          {cents!==null&&cents>remaining&&<p className="text-xs text-muted-foreground">Sanal bakiye yetersiz. Önce başlangıç bakiyesi oluşturun.</p>}
          <div className="flex flex-wrap gap-2"><button className="rounded-lg bg-primary px-4 py-2 text-sm font-semibold text-primary-foreground disabled:opacity-40" disabled={!ready||!calculation||cents===null||cents>remaining||wallet.tickets.length>=50} onClick={save}>Sanal kuponu kaydet</button><button className={button} onClick={()=>{setSelected([]);setEditor(null)}}>Temizle</button></div>
          <p className="text-xs text-muted-foreground">Hesap vergi ve gerçek bahis kurallarını içermez. Oran gözlemleri güncel İddaa teklifi değildir. Sonuçlar yalnızca doğrulanmış arşiv değerlendirmesi varsa işlenir.</p>
        </div>
      </Panel>
    </div>
    {notice&&<p role="status" className="rounded-lg border p-3 text-sm">{notice}</p>}
    <Panel><PanelHeader title="Sanal kupon geçmişi" description="Yerel kayıtlar · doğrulanmış sonuç yoksa beklemede kalır."/>
      {!wallet.tickets.length?<p className="p-4 text-sm text-muted-foreground">Henüz kayıt yok.</p>:wallet.tickets.map(t=>{
        const e=estimate(t.picks,t.stake,t.createdAt)
        return <article key={t.id} className="border-b p-4 last:border-0">
          <div className="flex flex-wrap justify-between gap-2"><h3 className="font-semibold">{dateFmt(t.createdAt)} · {t.picks.length} maç</h3><span className="rounded border px-2 py-1 text-xs">{t.result==='won'?'Tuttu':t.result==='lost'?'Tutmadı':'Sonuç bekleniyor'}</span></div>
          <p className="mt-2 text-sm">Tutar {money(t.stake)} · Toplam oran {e?fmt.format(e.totalOdds):'—'} · Olası dönüş {e?money(e.gross):'—'}</p>
          {t.picks.map(p=><p key={p.id} className="mt-1 text-xs text-muted-foreground">{p.home} – {p.away} · {markets[p.market].label} {markets[p.market].options[p.index]} · {fmt.format(p.odds)} ({p.source==='manual'?'Senaryo':'Gözlem'})</p>)}
        </article>
      })}
    </Panel>
  </div>
}
