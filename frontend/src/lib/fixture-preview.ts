'use client'
import { useEffect, useState } from 'react'
import { dayKey, type Match } from './data'
import type { Projection } from './virtual-wallet'

export function useFixtureModels(){
  const [models,setModels]=useState<Projection[]>([])
  const day=dayKey()
  useEffect(()=>{
    const controller=new AbortController()
    fetch('/api/v1/coupon-models?day='+day,{cache:'no-store',signal:AbortSignal.any([controller.signal,AbortSignal.timeout(65000)])})
      .then(r=>r.ok?r.json():null).then(body=>{if(Array.isArray(body?.items))setModels(body.items)})
      .catch(()=>{})
    return ()=>controller.abort()
  },[day])
  return models
}

export function verifiedSimulation(m:Match,models:Projection[]){
  const future=m.status==='yaklasan'&&m.kickoff>Date.now()
  const matched=models.filter(v=>v.id===m.id)
  const model=matched[0]
  const sim=matched.length===1&&future&&model.home===m.home.name&&model.away===m.away.name&&
    model.league===m.leagueKey&&Date.parse(model.kickoff)===m.kickoff&&Array.isArray(model.sample)&&model.sample.length===2&&model.sample.every(Number.isInteger)&&
    Math.min(...model.sample)>=5?model.simulation:null
  const trials=sim?.trials===10000&&Array.isArray(sim.outcomes)&&sim.outcomes.length===3&&sim.outcomes.reduce((a,b)=>a+b,0)===10000&&
    [...sim.outcomes,sim.btts,sim.over25].every(v=>Number.isInteger(v)&&v>=0&&v<=10000)?sim:null
  return trials
}

export function overviewPreview(m:Match,models:Projection[]):Match{
  if(m.probs || m.model!=='—' || m.score || m.experimental) return m
  const sim=verifiedSimulation(m,models)
  if(!sim)return m
  const [h,d,a]=sim.outcomes.map(n=>Math.round(n/100))
  return {...m,model:'Simülasyon',eligibility:'uygun',probs:{h,d,a},
    over25:m.over25??Math.round(sim.over25/100),btts:m.btts??Math.round(sim.btts/100)}
}
