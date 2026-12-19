'use client'
import Link from 'next/link'
import {useTracking,type Counts,type Tracking} from '@/lib/tracking'
import {Panel} from '@/components/ds/panel'

const timeZone='Europe/Istanbul'
const dayKey=(date:Date)=>date.toLocaleDateString('sv-SE',{timeZone})
const dayLabel=(day:string)=>new Date(day+'T12:00:00+03:00').toLocaleDateString('tr-TR',{day:'numeric',month:'long',timeZone})

function rate(c:Counts){
  const settled=c.correct+c.incorrect
  return settled?'%'+(100*c.correct/settled).toLocaleString('tr-TR',{maximumFractionDigits:1}):'Sonuç bekleniyor'
}

function Daily({data,league='all'}:{data?:Tracking;league?:string}){
  const today=dayKey(new Date())
  const stamp=data?.at?new Date(data.at):undefined
  const day=data?.history?.[today]??(stamp&&dayKey(stamp)===today?data?.periods?.['1']:undefined)
  const counts=league==='all'?day?.overall:day?.leagues[league]
  const measured=counts?counts.correct+counts.incorrect:0
  return <section aria-label="Günlük tutturma oranı" className="rounded-xl border border-primary/30 bg-primary/5 p-4" aria-live="polite">
    <div className="flex flex-wrap items-center justify-between gap-3">
      <div>
        <h2 className="font-semibold">Günlük tutturma oranı{data&&' · '+dayLabel(today)}</h2>
        {counts?<div className="mt-1 flex flex-wrap items-baseline gap-x-3">
          <strong className="text-2xl tabular-nums text-primary">{rate(counts)}</strong>
          <span className="text-sm tabular-nums">{counts.correct} tutan · {counts.incorrect} tutmayan · {counts.pending} bekleyen</span>
        </div>:<p role="status" className="text-sm">{!data?'Sonuçlar yükleniyor…':!data.periods&&data.status!=='EMPTY'?'Takip verisi alınamadı. Tekrar denenecek.':'Bugün için kayıtlı tahmin yok.'}</p>}
      </div>
      {stamp&&<span className="text-xs text-muted-foreground">{data?.status==='STALE'?'Son alınan veri':'Son güncelleme'} · {stamp.toLocaleString('tr-TR',{timeZone,dateStyle:'short',timeStyle:'short'})} TSİ</span>}
    </div>
    {counts&&<p className="mt-2 text-xs text-muted-foreground">{measured>0&&measured+' sonuçlanan maç · '}Maç başına tek ana tahmin. Bekleyenler hesaba katılmaz. Kaynak Bzzoiro.</p>}
  </section>
}

export function DailyLink(){
  const data=useTracking()
  return <Link href="/performans" className="block rounded-xl hover:bg-primary/5"><Daily data={data}/></Link>
}

export function TrackingSummary({days,league,tracking}:{days:string;league:string;tracking?:Tracking}){
  const period=tracking?.periods?.[days]
  const all=league==='all'
  const selected=all?period?.overall:period?.leagues[league]
  const today=dayKey(new Date())
  const start=new Date(today+'T12:00:00Z')
  start.setUTCDate(start.getUTCDate()-Number(days)+1)
  const entries=Object.entries(tracking?.history??{}).filter(([day])=>day>=dayKey(start)&&day<=today).sort(([a],[b])=>b.localeCompare(a))
  return <>
    <Daily data={tracking} league={league}/>
    {period&&<Panel className="space-y-3 p-4">
      <h2 className="font-semibold">Gün gün ana tahminler · Son {days} gün</h2>
      <div className="flex flex-wrap gap-x-6 gap-y-1 text-sm">
        <span>Ana tahmin <b>{selected?rate(selected):'Kayıt yok'}</b></span>
        {all&&<span>Telegram kuponu <b>{period.coupons.correct+period.coupons.incorrect+period.coupons.pending?rate(period.coupons):'Kayıt yok'}</b> · {period.coupons.correct} tutan · {period.coupons.incorrect} tutmayan · {period.coupons.pending} bekleyen</span>}
      </div>
      {entries.length>0&&<div className="max-h-72 overflow-auto">
        <table className="w-full text-right text-xs tabular-nums sm:text-sm">
          <thead className="sticky top-0 bg-card"><tr><th className="py-2 text-left">Tarih</th><th>Doğru</th><th>Yanlış</th><th>Bekleyen</th><th>İsabet</th></tr></thead>
          <tbody>{entries.map(([day,row])=>{
            const c=all?row.overall:row.leagues[league]
            return c&&<tr key={day} className="border-t"><th scope="row" className="py-2 text-left font-medium">{dayLabel(day)}</th><td>{c.correct}</td><td>{c.incorrect}</td><td>{c.pending}</td><td className="font-semibold text-primary">{c.correct+c.incorrect?rate(c):'—'}</td></tr>
          })}</tbody>
        </table>
      </div>}
      <p className="text-xs text-muted-foreground">Sonuçlar maçın oynandığı güne yazılır. Telegram kuponları ayrı hesaplanır.</p>
    </Panel>}
  </>
}
