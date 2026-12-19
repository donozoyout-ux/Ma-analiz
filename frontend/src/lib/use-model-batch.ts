'use client'
import {useEffect,useState} from 'react'
import type {Projection} from './virtual-wallet'

type Batch={day:string;items:Projection[];technical?:string;error?:boolean}
export function useModelBatch(day:string,retry=0){
  const [batch,set]=useState<Batch>()
  useEffect(()=>{
    if(!day)return
    const controller=new AbortController()
    let timer:number|undefined, failures=0, polls=0
    const signal=controller.signal
    async function load(){
      if(document.hidden){timer=window.setTimeout(load,15000);return}
      try{
        const r=await fetch('/api/v1/coupon-models?day='+day,{cache:'no-store',signal:AbortSignal.any([signal,AbortSignal.timeout(65000)])})
        if(!r.ok)throw Error()
        const data=await r.json()
        if(signal.aborted)return
        if(['LOADING','EXPANDING'].includes(data.state)&&polls++<28){timer=window.setTimeout(load,5000);return}
        if(data.state!=='READY'||!Array.isArray(data.items))throw Error()
        failures=0
        set({day,items:data.items,technical:data.technical})
        if(data.technical==='LOADING')timer=window.setTimeout(load,++polls<8?15000:30000)
      }catch{
        if(signal.aborted)return
        if(++failures<3)timer=window.setTimeout(load,failures*4000)
        else set(prev=>({day,items:prev?.day===day?prev.items:[],error:true}))
      }
    }
    set(undefined)
    void load()
    return ()=>{controller.abort();window.clearTimeout(timer)}
  },[day,retry])
  return day&&batch?.day===day?batch:undefined
}
