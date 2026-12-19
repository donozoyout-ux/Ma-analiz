'use client'
import {useEffect,useState} from 'react'

export type Counts={correct:number;incorrect:number;pending:number}
type Period={overall:Counts;coupons:Counts;leagues:Record<string,Counts>}
type Decision={home:string;away:string;league:string;kickoff:string;label:string;percent:number}
export type Tracking={history?:Record<string,Omit<Period,"coupons">>;at?:string;periods?:Record<string,Period>;decisions?:Record<string,Decision>;status?:string}

let current:Promise<Tracking>|undefined,expires=0
export function useTracking(){
  const [data,set]=useState<Tracking>()
  useEffect(()=>{
    let active=true
    function load(){
      if(document.hidden)return
      if(!current||Date.now()>=expires){
        expires=Date.now()+120000
        current=fetch('/api/v1/v107/tracking',{cache:'no-store',signal:AbortSignal.timeout(25000)})
          .then(r=>r.ok?r.json():Promise.reject()).catch(()=>({status:'UNAVAILABLE'}))
      }
      current.then(result=>{
        if(active)set(previous=>result.status==='UNAVAILABLE'&&previous?.periods?{...previous,status:'STALE'}:result)
      })
    }
    load()
    const timer=window.setInterval(load,180000)
    document.addEventListener('visibilitychange',load)
    return ()=>{active=false;window.clearInterval(timer);document.removeEventListener('visibilitychange',load)}
  },[])
  return data
}
