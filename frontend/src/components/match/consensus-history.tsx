'use client'
import {useState} from 'react'
import {TrendingUp} from 'lucide-react'
import {MARKET_FIELDS,inRange,marketSnapshot,price,type OddsObservation} from '@/lib/odds-history'
const colors=['#34d399','#60a5fa','#fbbf24']
const fmt=(v:number|null)=>v===null?'—':v.toLocaleString('tr-TR',{minimumFractionDigits:2,maximumFractionDigits:2})
const stamp=(s:string)=>new Date(s).toLocaleString('tr-TR',{timeZone:'Europe/Istanbul',day:'2-digit',month:'2-digit',hour:'2-digit',minute:'2-digit'})

export function ConsensusHistory({rows,range}:{rows:OddsObservation[];range:string}){
  const [key,setKey]=useState('1x2')
  const spec=MARKET_FIELDS[key], shown=inRange(rows,range)
  const points=shown.flatMap(r=>spec.fields.map(f=>price(r.odds[f])).filter((v):v is number=>v!==null))
  const snapshot=marketSnapshot(rows,key,spec.labels)
  if(!rows.length)return <div className="flex min-h-52 items-center justify-center rounded-md border border-dashed p-4"><div className="flex flex-col items-center gap-2 text-center"><TrendingUp className="size-8 text-muted-foreground"/><p className="text-sm font-medium">Oran geçmişi mevcut değil</p><p className="max-w-xs text-xs text-muted-foreground">Doğrulanmış zaman damgalı piyasa kayıtları olmadan grafik çizilmez.</p></div></div>
  const lo=points.length?Math.min(...points):1,hi=points.length?Math.max(...points):2
  const pad=Math.max((hi-lo)*0.1,0.05),min=lo-pad,max=hi+pad
  const start=Date.parse(shown[0]?.observed_at??''),end=Date.parse(shown[shown.length-1]?.observed_at??'')
  const x=(s:string)=>end===start?180:38+ (Date.parse(s)-start)/(end-start)*306
  const y=(n:number)=>12+(max-n)/(max-min)*142
  return <section data-consensus-history="" className="flex min-w-0 flex-col gap-3">
    <label className="flex flex-col gap-1 text-xs text-muted-foreground">Grafik pazarı<select aria-label="Grafik pazarı" value={key} onChange={e=>setKey(e.target.value)} className="h-9 rounded-md border bg-surface px-2 text-sm text-foreground">{Object.entries(MARKET_FIELDS).map(([k,m])=><option key={k} value={k}>{m.title}</option>)}</select></label>
    <div className="grid grid-cols-2 gap-2 sm:grid-cols-3">{spec.labels.map((label,i)=><div key={label} className="rounded-md border p-2"><p className="text-xs text-muted-foreground"><span style={{color:colors[i]}}>●</span> {label}</p><p className="font-mono text-sm">{fmt(snapshot?.current[i]??null)}</p><p className="text-[10px] text-muted-foreground">İlk: {fmt(snapshot?.first[i]??null)}</p></div>)}</div>
    {points.length?<figure className="min-w-0 rounded-md border p-2">
      <svg viewBox="0 0 360 178" className="w-full" role="img" aria-label={spec.title+' doğrulanmış oran gözlemleri'}>
        {[0,1,2,3].map(i=>{const n=min+(max-min)*i/3;return <g key={i}><line x1="38" x2="344" y1={y(n)} y2={y(n)} stroke="currentColor" opacity=".12"/><text x="2" y={y(n)+3} fontSize="9" fill="currentColor">{fmt(n)}</text></g>})}
        {spec.fields.map((f,i)=><g key={f}>{shown.map((r,j)=>{const v=price(r.odds[f]),prev=j?price(shown[j-1].odds[f]):null;return v===null?null:<g key={r.observed_at}>{prev!==null&&<line x1={x(shown[j-1].observed_at)} y1={y(prev)} x2={x(r.observed_at)} y2={y(v)} stroke={colors[i]} strokeWidth="1.6"/>}<circle cx={x(r.observed_at)} cy={y(v)} r="2.5" fill={colors[i]}><title>{stamp(r.observed_at)} · {spec.labels[i]}: {fmt(v)}</title></circle></g>})}</g>)}
      </svg>
      <figcaption className="flex justify-between gap-2 text-[10px] text-muted-foreground"><span>{stamp(shown[0].observed_at)}</span><span>{stamp(shown[shown.length-1].observed_at)}</span></figcaption>
      <p className="mt-2 text-xs text-muted-foreground">{shown.length} gözlem · zaman ekseni gerçek kayıt saatidir; boş değerler birleştirilmez.</p>
    </figure>:<p className="rounded-md border border-dashed p-4 text-xs text-muted-foreground">Seçilen pazarda veya aralıkta kayıt yok.</p>}
    <div className="min-w-0 overflow-x-auto"><table className="w-full text-xs"><thead><tr className="border-b text-muted-foreground"><th className="py-2 text-left">Gözlem (TSİ)</th>{spec.labels.map(l=><th key={l} className="px-1 text-right">{l}</th>)}</tr></thead><tbody>{shown.slice(-8).reverse().map(r=><tr key={r.observed_at} className="border-b"><td className="py-1.5">{stamp(r.observed_at)}</td>{spec.fields.map(f=><td key={f} className="px-1 text-right font-mono">{fmt(price(r.odds[f]))}</td>)}</tr>)}</tbody></table></div>
    <p className="text-xs text-muted-foreground">Bzzoiro konsensüs · son gözlem {stamp(rows[rows.length-1].observed_at)} · sağlayıcı son sorgulama {stamp(rows[rows.length-1].provider_last_polled_at)}. İlk/son gözlem, kesin açılış/kapanış değildir.</p>
  </section>
}
