'use client'

import { useEffect,useState } from 'react'
import Link from 'next/link'
import { FeaturedPick } from '@/components/match/match-parts'
import { calendarMarkets } from '@/lib/single-pick'
import { dayKey } from '@/lib/data'

export const homeLeagues:Record<string,string>={
  'tr.1':'Süper Lig','nl.1':'Eredivisie','be.1':'Pro League','en.2':'Championship',
}
export const isHomeLeague=(key:string)=>Object.hasOwn(homeLeagues,key)
type Row={id?:string;day:string;time:string|null;home:string;away:string;source?:string;kickoff?:string;halves?:number[]
  preview?:{probabilities:Record<string,number[]>;sample:number[];through:string[];reference:number}}
type Schedule={day:string;leagues:Record<string,Row[]|null>}

export function useHomeCalendar(){
  const [data,set]=useState<Schedule>()
  useEffect(()=>{
    let active=true
    let controller:AbortController|undefined
    function load(){
      controller?.abort()
      const abort=new AbortController()
      controller=abort
      fetch('/api/v1/home-calendar',{cache:'no-store',signal:AbortSignal.any([abort.signal,AbortSignal.timeout(60000)])})
        .then(r=>{if(!r.ok)throw Error();return r.json()})
        .then((body:Schedule)=>{
          if(body.day!==dayKey()||!body.leagues)throw Error()
          if(active&&!abort.signal.aborted)set(body)
        }).catch(()=>{if(active&&!abort.signal.aborted)set({day:dayKey(),leagues:{}})})
    }
    load()
    const timer=setInterval(()=>{if(!document.hidden)load()},900000)
    return ()=>{active=false;controller?.abort();clearInterval(timer)}
  },[])
  return data
}

export function CalendarRows({league,rows,today}:{league:string;rows:Row[];today:string}){
  return <div className="grid gap-2 md:grid-cols-2 xl:grid-cols-3">
    {rows.map(r=><article key={[league,r.day,r.home,r.away].join('/')} className="min-w-0 rounded-xl border bg-card p-4">
      <div className="flex flex-wrap justify-between gap-1 text-xs font-medium">
        <span className="text-primary">{homeLeagues[league]}</span>
        <span>{r.day===today?'Bugün':new Date(r.day+'T12:00:00Z').toLocaleDateString('tr-TR',{timeZone:'Europe/Istanbul',day:'numeric',month:'short',weekday:'short'})} · {r.time?r.time+' TSİ':'Saat açıklanmadı'}</span>
      </div>
      <p className="my-2 break-words text-sm font-semibold">{r.home} – {r.away}</p>
      {r.kickoff && r.preview && <FeaturedPick match={{
        status: 'yaklasan', kickoff: Date.parse(r.kickoff), ...calendarMarkets(r.preview.probabilities),
      }} />}
      {r.preview&&r.kickoff&&Date.parse(r.kickoff)>Date.now()?<details className="text-xs">
        <summary className="cursor-pointer font-semibold text-primary">Sezon analizi · 1 / X / 2 · {r.preview.probabilities['1X2'].map(p=>'%'+(100*p).toLocaleString('tr-TR',{maximumFractionDigits:1})).join(' / ')}</summary>
        <div className="mt-3 space-y-2">
          <p>Bzzoiro · {r.preview.sample.join(' / ')} takım maçı · {r.preview.reference} lig maçı</p>
          <p>Son skorlar {r.preview.through.join(' / ')}</p>
          {['BTTS','OVER_1.5','OVER_2.5','OVER_3.5'].map((k,i)=><div key={k} className="flex justify-between"><span>{['Karşılıklı gol var','1,5 üst','2,5 üst','3,5 üst'][i]}</span><b>%{(100*r.preview!.probabilities[k][1]).toLocaleString('tr-TR',{maximumFractionDigits:1})}</b></div>)}
          {r.halves&&<p>{r.halves[0]} maçta ortalama gol · İlk yarı {r.halves[1]} · İkinci yarı {r.halves[2]}</p>}
          <p className="text-muted-foreground">Bu sezonun lig verileriyle hesaplanan önizleme. İsabet kaydına katılmaz.</p>
        </div>
      </details>:<span className="text-xs text-muted-foreground">{r.source??(['nl.1','en.2'].includes(league)?'OpenFootball':'Bzzoiro')} · Yalnızca fikstür</span>}
      {r.id&&<Link className="mt-3 block text-right text-xs font-semibold text-primary" href={'/mac-analisti?week=1&mac='+encodeURIComponent(r.id)}>Maç analizi ↗</Link>}
    </article>)}
  </div>
}
