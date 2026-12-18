'use client'

import { useEffect,useState } from 'react'
import { dayKey } from '@/lib/data'

export const homeLeagues:Record<string,string>={
  'tr.1':'Süper Lig','nl.1':'Eredivisie','be.1':'Pro League','en.2':'Championship',
}
export const isHomeLeague=(key:string)=>Object.hasOwn(homeLeagues,key)
type Row={day:string;time:string|null;home:string;away:string}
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
      <span className="text-xs text-muted-foreground">{['nl.1','en.2'].includes(league)?'OpenFootball':'Bzzoiro'} · Yalnızca fikstür</span>
    </article>)}
  </div>
}
