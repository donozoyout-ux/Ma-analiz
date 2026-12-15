'use client'
import { useEffect, useState } from 'react'
import { PageHeader, Panel, PanelHeader } from '@/components/ds/panel'
import { dayKey, read } from '@/lib/data'
import { candidates, summarize, type Fixture, type Publication, type Leg } from '@/lib/paper-coupon'

const fmt = new Intl.NumberFormat('tr-TR',{maximumFractionDigits:2})
export default function CouponPage() {
  const [offset,setOffset]=useState(0)
  const [data,setData]=useState<{fixtures:Fixture[];predictions:Publication[]}|null>(null)
  const [error,setError]=useState(false)
  const [selected,setSelected]=useState<Leg[]>([])
  const [now,setNow]=useState(0)
  const [attempt,setAttempt]=useState(0)
  useEffect(()=>{
    let active=true
    setData(null);setError(false);setSelected([]);setNow(Date.now())
    Promise.all([
      read<{matches:Fixture[]}>('fixtures/daily?day='+dayKey(offset)+'&odds=true'),
      read<{predictions:Publication[];status:string}>('v6/daily/predictions?recent=true')
    ]).then(([f,p])=>{if(active)setData({fixtures:f.matches.filter(m=>m.date===dayKey(offset)),predictions:p.status==='EXPERIMENTAL'?p.predictions:[]})})
      .catch(()=>{if(active)setError(true)})
    const timer=window.setInterval(()=>setNow(Date.now()),1000)
    return ()=>{active=false;window.clearInterval(timer)}
  },[offset,attempt])
  const rows=data?candidates(data.fixtures,data.predictions,now):[]
  const ids=[...new Set(rows.map(r=>r.id))]
  const current=selected.filter(l=>rows.some(r=>r.id===l.id&&r.market===l.market&&r.selection===l.selection&&r.hash===l.hash))
  const report=summarize(current,now)
  return <div className="flex flex-col gap-5">
    <PageHeader eyebrow="Deneysel · Sanal kupon" title="Kupon simülasyonu" description="R2'deki maç öncesi tahminleri inceleyin ve en fazla bir seçim/maç olacak şekilde sanal bir kombinasyon oluşturun. Gerçek bahis veya ödeme işlemi yoktur." />
    <div className="flex flex-wrap gap-2">
      {[0,1].map(n=><button key={n} aria-pressed={offset===n} className="rounded-lg border px-4 py-2 text-sm" onClick={()=>setOffset(n)}>{n===0?'Bugün':'Yarın'}</button>)}
      <button className="rounded-lg border px-4 py-2 text-sm" onClick={()=>setAttempt(n=>n+1)}>Veriyi yenile</button>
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
      <Panel><PanelHeader title="Sanal seçimler" description="2–5 farklı maç. Seçimler yalnızca bu oturumda tutulur." />
        <div className="space-y-3 p-4">
          {current.map(l=><div key={l.id} className="rounded-lg border p-3 text-sm">
            <p className="font-semibold">{l.match}</p><p>{l.label} · {l.selection} · %{fmt.format(l.probability*100)}</p>
            <p className="text-xs text-muted-foreground">Model kaydı: {l.hash.slice(0,12)} · {l.quoteAt?'Oran gözlemi '+new Date(l.quoteAt).toLocaleString('tr-TR',{timeZone:'Europe/Istanbul'}):'Oran yok'}</p>
            <button className="mt-2 underline" onClick={()=>setSelected(prev=>prev.filter(s=>s.id!==l.id))}>Kaldır</button>
          </div>)}
          <p>Seçim: {current.length}/5</p>
          <p>Gözlenen toplam oran: {report?.totalQuote==null?'—':fmt.format(report.totalQuote)}</p>
          <p className="text-xs text-muted-foreground">Oranlar geçmiş piyasa gözlemleridir; güncel teklif veya kazanç garantisi değildir. Ortak olasılık bağımsızlık varsayımı olmadan hesaplanmaz. Kalıcı kupon kaydı ve otomatik sonuçlandırma henüz kapalı.</p>
          <button className="rounded-lg border px-4 py-2" onClick={()=>setSelected([])}>Temizle</button>
        </div>
      </Panel>
    </div>
  </div>
}
