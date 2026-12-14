'use client'

import { useEffect, useState } from 'react'
import { StatCard, StatGrid } from '@/components/ds/status'

type Coverage = {status:string; base_matches:number;additional_score_matches:number;total_matches:number;full_technical_matches:number;training:boolean;publishable:boolean}

export function HistoryCoverage() {
  const [data, setData] = useState<Coverage | null>(null)
  const [failed, setFailed] = useState(false)
  useEffect(() => {
    let active = true
    const controller = new AbortController()
    const timeout = setTimeout(() => controller.abort(), 12000)
    fetch('/api/v1/v751/history-coverage',{cache:'no-store',signal:controller.signal})
      .then(r=>{if(!r.ok)throw Error('archive');return r.json()})
      .then((r:Coverage)=>{
        if(!active)return
        if(r.status==='MANIFEST_VERIFIED' && r.training===false && r.publishable===false &&
          [r.base_matches,r.additional_score_matches,r.total_matches,r.full_technical_matches].every(n=>Number.isSafeInteger(n)&&n>=0) &&
          r.total_matches===r.base_matches+r.additional_score_matches) setData(r)
        else if(r.status!=='NOT_CONFIGURED')setFailed(true)
      }).catch(()=>{if(active)setFailed(true)}).finally(()=>clearTimeout(timeout))
    return ()=>{active=false;clearTimeout(timeout);controller.abort()}
  },[])
  if(!data) return failed ? <p className="text-xs text-muted-foreground">Ek tarihsel arşiv manifesti doğrulanamadı.</p> : null
  const fmt=(n:number)=>n.toLocaleString('tr-TR')
  return <section aria-label="Tarihsel arşiv kapsamı" className="space-y-2">
    <h2 className="text-sm font-semibold">Tarihsel arşiv · R2 manifest kapsamı</h2>
    <StatGrid cols={4}>
      <StatCard label="Toplam maç" value={fmt(data.total_matches)} hint="Özel arşiv · bağımsız sonuç teyidi değildir"/>
      <StatCard label="Temel arşiv" value={fmt(data.base_matches)} hint="Mevcut sağlayıcı kapsamı"/>
      <StatCard label="Ek skor arşivi" value={fmt(data.additional_score_matches)} hint="Çapraz eşleşen tarihsel skorlar"/>
      <StatCard label="Tam teknik veri" value={fmt(data.full_technical_matches)} hint="Korner, ilk yarı korneri, kart ve hakem"/>
    </StatGrid>
    <p className="text-xs text-muted-foreground">Ek arşiv araştırma amaçlıdır; otomatik eğitim ve ham veri yayını kapalıdır. Sayılar manifest kapsamıdır.</p>
  </section>
}
