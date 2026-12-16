'use client'
import { useEffect, useState } from 'react'
import VirtualCoupon from '@/components/virtual-coupon'
import { PageHeader, Panel, PanelHeader } from '@/components/ds/panel'
import { dayKey, read } from '@/lib/data'
import { candidates, summarize, sampleCoupon, legResult, readSaved, type SavedCoupon, type Fixture, type Publication, type Leg } from '@/lib/paper-coupon'

const storageKey='mac-analisti-paper-coupons-v1'
const fmt = new Intl.NumberFormat('tr-TR',{maximumFractionDigits:2})
function LegacyCouponPage() {
  const [offset,setOffset]=useState(0)
  const [data,setData]=useState<{fixtures:Fixture[];predictions:Publication[]}|null>(null)
  const [error,setError]=useState(false)
  const [selected,setSelected]=useState<Leg[]>([])
  const [now,setNow]=useState(0)
  const [attempt,setAttempt]=useState(0)
  const [saved,setSaved]=useState<SavedCoupon[]>([])
  const [notice,setNotice]=useState('')
  useEffect(()=>{try{setSaved(readSaved(localStorage.getItem(storageKey)))}catch{setNotice('Tarayıcı depolaması kullanılamıyor.')}},[])
  useEffect(()=>{
    let active=true
    const day=dayKey(offset)
    setData(null);setError(false);setSelected([]);setNow(Date.now())
    Promise.all([
      read<{matches:Fixture[]}>('fixtures/daily?day='+day+'&odds=true'),
      read<{predictions:Publication[];status:string;storage?:string;publishable?:boolean}>('v6/daily/predictions?recent=true')
    ]).then(([f,p])=>{if(active)setData({fixtures:f.matches.filter(m=>m.date===day),predictions:p.status==='EXPERIMENTAL'&&p.storage==='R2_VERIFIED'&&p.publishable===false?p.predictions:[]})})
      .catch(()=>{if(active)setError(true)})
    const timer=window.setInterval(()=>setNow(Date.now()),1000)
    return ()=>{active=false;window.clearInterval(timer)}
  },[offset,attempt])
  const rows=data?candidates(data.fixtures,data.predictions,now):[]
  const ids=[...new Set(rows.map(r=>r.id))]
  const current=selected.filter(l=>rows.some(r=>r.id===l.id&&r.market===l.market&&r.selection===l.selection&&r.hash===l.hash))
  const report=summarize(current,now)
  const example=sampleCoupon(rows,now)
  function saveCoupon(){
    const stamp=Date.now()
    if(!summarize(current,stamp))return
    if(saved.length>=50){setNotice('50 yerel kayıt sınırına ulaşıldı.');return}
    const record:SavedCoupon={id:crypto.randomUUID(),createdAt:stamp,legs:current}
    try{const next=[record,...readSaved(localStorage.getItem(storageKey))];if(next.length>50)throw Error('limit');localStorage.setItem(storageKey,JSON.stringify(next));setSaved(next);setNotice('Sanal kayıt bu tarayıcıya kaydedildi.');setSelected([])}catch{setNotice('Yerel kayıt başarısız. R2 değiştirilmedi.')}
  }
  return <div className="flex flex-col gap-5">
    <PageHeader eyebrow="Deneysel · Sanal kupon" title="Kupon simülasyonu" description="R2'deki maç öncesi tahminleri inceleyin ve en fazla bir seçim/maç olacak şekilde sanal bir kombinasyon oluşturun. Gerçek bahis veya ödeme işlemi yoktur." />
    <div className="flex flex-wrap gap-2">
      {[0,1].map(n=><button key={n} aria-pressed={offset===n} className="rounded-lg border px-4 py-2 text-sm" onClick={()=>setOffset(n)}>{n===0?'Bugün':'Yarın'}</button>)}
      <button className="rounded-lg border px-4 py-2 text-sm" onClick={()=>setAttempt(n=>n+1)}>Veriyi yenile</button>
      <button className="rounded-lg border px-4 py-2 text-sm disabled:opacity-50" disabled={!example.length} onClick={()=>setSelected(example)}>Otomatik sanal örnek</button>
    </div>
    <div className="grid gap-4 lg:grid-cols-[minmax(0,2fr)_minmax(0,1fr)]">
      <Panel><PanelHeader title="Maçlar ve pazarlar" description="Yalnızca kimliği ve başlangıç zamanı eşleşen, henüz başlamamış maçlar." />
        {error?<p role="alert" className="p-4">R2 verisi okunamadı. Yeniden deneyin.</p>:!data?<p role="status" className="p-4">Veriler okunuyor…</p>:!ids.length?<p role="status" className="p-4">Uygun maç öncesi tahmin yok. Veri uydurulmaz.</p>:ids.map(id=>{
          const legs=rows.filter(r=>r.id===id)
          return <article key={id} className="border-t p-4">
            <h3 className="font-semibold">{legs[0].match}</h3><p className="text-xs text-muted-foreground">{legs[0].league} · {new Date(legs[0].kickoff).toLocaleString('tr-TR',{timeZone:'Europe/Istanbul'})}</p>
            {[...new Set(legs.map(l=>l.market))].map(m=><div key={m} className="mt-3">
              <div className="text-xs text-muted-foreground">{legs.find(l=>l.market===m)!.label}</div>
              <div className="mt-1 flex flex-wrap gap-2">{legs.filter(l=>l.market===m).map(l=><button key={l.selection} aria-pressed={current.some(s=>s.id===l.id&&s.market===l.market&&s.selection===l.selection)}
                disabled={current.length>=5&&!current.some(s=>s.id===id)} className="rounded-lg border px-3 py-2 text-left text-sm aria-pressed:bg-muted disabled:opacity-50"
                onClick={()=>setSelected(prev=>[...prev.filter(s=>s.id!==id&&s.kickoff>now),l].slice(0,5))}>
                {l.selection} · %{fmt.format(l.probability*100)} <span className="block text-xs text-muted-foreground">Oran gözlemi: {l.quote===null?'—':fmt.format(l.quote)}</span>
              </button>)}</div>
            </div>)}
          </article>
        })}
      </Panel>
      <Panel><PanelHeader title="Sanal seçimler" description="2–5 farklı maç. Sanal örnekler yalnızca bu tarayıcıda saklanabilir." />
        <div className="space-y-3 p-4">
          {current.map(l=><div key={l.id} className="rounded-lg border p-3 text-sm">
            <p className="font-semibold">{l.match}</p><p>{l.label} · {l.selection} · %{fmt.format(l.probability*100)}</p>
            <p className="text-xs text-muted-foreground">Model kaydı: {l.hash.slice(0,12)} · {l.quoteAt?'Oran gözlemi '+new Date(l.quoteAt).toLocaleString('tr-TR',{timeZone:'Europe/Istanbul'}):'Oran yok'}</p>
            <button className="mt-2 underline" onClick={()=>setSelected(prev=>prev.filter(s=>s.id!==l.id))}>Kaldır</button>
          </div>)}
          <p>Seçim: {current.length}/5</p>
          <p>Gözlenen toplam oran: {report?.totalQuote==null?'—':fmt.format(report.totalQuote)}</p>
          <p className="text-xs text-muted-foreground">Oranlar geçmiş piyasa gözlemleridir; güncel teklif veya kazanç garantisi değildir. Ortak olasılık bağımsızlık varsayımı olmadan hesaplanmaz. Sunucu ve Telegram yayını kapalı; yerel sonuçlar yalnızca doğrulanmış verilerden hesaplanır.</p>
          <div className="flex flex-wrap gap-2"><button className="rounded-lg border px-4 py-2" onClick={()=>setSelected([])}>Temizle</button><button disabled={!report} className="rounded-lg border px-4 py-2 disabled:opacity-50" onClick={saveCoupon}>Yerel kaydet</button></div>
          {notice&&<p role="status">{notice}</p>}
        </div>
      </Panel>
    </div>
    <Panel><PanelHeader title="Yerel sanal kupon geçmişi" description="Bu tarayıcıya kaydedilen örnekler. İki kaynakla doğrulanmayan sonuçlar bekler." />
      {!saved.length?<p className="p-4 text-sm">Henüz yerel kayıt yok.</p>:saved.map(c=>{const results=c.legs.map(l=>legResult(l,data?.predictions??[],now));return <article key={c.id} className="border-t p-4"><h3 className="font-semibold">{new Date(c.createdAt).toLocaleString('tr-TR',{timeZone:'Europe/Istanbul'})} · {c.legs.length} maç</h3><p className="text-sm">{results.includes('Tutmadı')?'En az bir seçim tutmadı':results.every(r=>r==='Tuttu')?'Tüm seçimler doğrulandı':'Sonuç doğrulaması bekleniyor'}</p>{c.legs.map((l,i)=><p key={l.id} className="mt-1 text-sm text-muted-foreground">{l.match} · {l.label} {l.selection} · {results[i]}</p>)}</article>})}
    </Panel>
  </div>
}

export default function CouponPage(){
  const [legacy,setLegacy]=useState(false)
  return <div className="flex flex-col gap-4">
    <nav aria-label="Kupon görünümü" className="flex flex-wrap gap-2">
      <button className="rounded-lg border px-4 py-2 text-sm aria-pressed:border-primary aria-pressed:bg-primary/10" aria-pressed={!legacy} onClick={()=>setLegacy(false)}>Sanal TL kuponu</button>
      <button className="rounded-lg border px-4 py-2 text-sm aria-pressed:border-primary aria-pressed:bg-primary/10" aria-pressed={legacy} onClick={()=>setLegacy(true)}>Model örnekleri ve eski kayıtlar</button>
    </nav>
    {legacy?<LegacyCouponPage/>:<VirtualCoupon/>}
  </div>
}
