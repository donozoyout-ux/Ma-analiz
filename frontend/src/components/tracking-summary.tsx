import {useTracking,type Counts} from '@/lib/tracking'
import {Panel} from '@/components/ds/panel'

function Line({title,counts}:{title:string;counts?:Counts}){
  const n=counts?counts.correct+counts.incorrect:0
  return <div className="rounded-lg border p-3">
    <p className="text-xs text-muted-foreground">{title}</p>
    <strong className="text-xl tabular-nums">{counts&&n?'%'+(counts.correct*100/n).toLocaleString('tr-TR',{maximumFractionDigits:1}):'—'}</strong>
    <p className="text-xs">{counts?counts.correct+' tutan · '+counts.incorrect+' tutmayan · '+counts.pending+' bekleyen':'Kayıt yok'}</p>
  </div>
}

export function TrackingSummary({days,league}:{days:string;league:string}){
  const tracking=useTracking()
  const period=tracking?.periods?.[days]
  const daily=tracking?.periods?.['1']
  const all=league==='all'||league==='Tümü'
  return <Panel className="space-y-3 p-4">
    <h2 className="font-semibold">Sanal tahmin ve Telegram takibi</h2>
    {period&&tracking?.at?<><div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-3">
      <Line title="Kayıt günü · Ana tahmin" counts={all?daily?.overall:daily?.leagues[league]}/>
      <Line title={days+' gün · Ana tahmin'} counts={all?period.overall:period.leagues[league]}/>
      {all&&<Line title={days+' gün · Telegram kuponu'} counts={period.coupons}/>}
    </div>
    <p className="text-xs text-muted-foreground">Son kayıt {new Date(tracking.at).toLocaleString('tr-TR',{timeZone:'Europe/Istanbul'})} TSİ · Bzzoiro maç sonu sonuçları. Her maç bir kez sayılır. Bekleyenler ve alternatifler yüzdeye katılmaz. İki kaynaklı isabet hesabından ayrıdır.</p></>:
    <p role="status" className="text-sm text-muted-foreground">{!tracking?'Takip kayıtları yükleniyor…':tracking.status==='EMPTY'?'İlk maç öncesi kayıt bekleniyor.':'Takip kayıtları şu an alınamadı.'}</p>}
  </Panel>
}
