'use client'

import { useEffect, useState } from 'react'

type Summary = Record<string, {correct:number;wrong:number;pending:number;void:number;rate:number|null}>

export function PrimaryStats() {
  const [stats, setStats] = useState<Summary>({})
  useEffect(() => {
    let active = true
    async function refresh() {
      try {
        const response = await fetch('/api/v1/v75/performance', {cache:'no-store', signal:AbortSignal.timeout(10000)})
        if (!response.ok) throw Error()
        const data = await response.json()
        if (active) setStats(data.stats ?? {})
      } catch { if (active) setStats({}) }
    }
    void refresh()
    const timer = setInterval(refresh, 60000)
    return () => {active=false;clearInterval(timer)}
  }, [])
  return <section aria-label="Deneysel ana tahmin başarı oranları" className="absolute inset-x-0 top-1/2 -translate-y-1/2 md:top-14 md:translate-y-0 z-20 mx-auto max-w-lg rounded-xl border bg-card/95 p-2 text-center text-xs shadow-sm">
    <p className="mb-1 text-muted-foreground">Deneysel ana tahminler · Doğru / doğrulanmış maç</p>
    <div className="grid grid-cols-4">{['Bugün','7 gün','30 gün','Toplam'].map((label,i)=>{
      const row=stats[['1','7','30','0'][i]]
      return <div key={label}>{label}<strong className="block tabular-nums">{row?.rate==null?'—':row.rate.toLocaleString('tr-TR',{style:'percent',maximumFractionDigits:1})}</strong>
        {row && <span>{row.correct}/{row.correct+row.wrong}<br/>{row.pending} bekliyor</span>}</div>
    })}</div>
    {stats['0'] && stats['0'].correct+stats['0'].wrong>0 &&
      <p className="mt-1 text-muted-foreground">Skor kontrolü · <a className="underline" href="https://www.openligadb.de/lizenz">OpenLigaDB · ODbL 1.0</a></p>}
  </section>
}
