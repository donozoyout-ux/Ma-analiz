'use client'

import { useEffect, useState } from 'react'
import { Panel, PanelHeader } from '@/components/ds/panel'
import { StatCard, StatGrid } from '@/components/ds/status'

type ScopeRow = { league:string; season:string; matches:number; source:'base'|'score_only' }
type Scope = {status:'MANIFEST_VERIFIED'; base_matches:number;additional_score_matches:number;total_matches:number;full_technical_matches:number;training:false;publishable:false;league_seasons:ScopeRow[]}
const names: Record<string,string> = {
  'en.pl':'Premier League','en.2':'Championship','en.3':'League One','en.4':'League Two',
  'de.bl1':'Bundesliga','de.2':'2. Bundesliga','es.1':'La Liga','it.1':'Serie A',
  'fr.1':'Ligue 1','be.1':'Pro League','tr.1':'Süper Lig','gr.1':'Super League',
  'nl.1':'Eredivisie','pt.1':'Primeira Liga','sco.1':'İskoçya Premiership',
  'uefa.cl':'Şampiyonlar Ligi','uefa.el':'Avrupa Ligi','uefa.ecl':'Konferans Ligi',
}
const fmt=(n:number)=>n.toLocaleString('tr-TR')
const label=(league:string)=>names[league]??league
function valid(r:Scope):boolean {
  if(!r || r.status!=='MANIFEST_VERIFIED' || r.training!==false || r.publishable!==false ||
     ![r.base_matches,r.additional_score_matches,r.total_matches,r.full_technical_matches].every(n=>Number.isSafeInteger(n)&&n>=0) ||
     r.total_matches!==r.base_matches+r.additional_score_matches || r.full_technical_matches>r.base_matches ||
     !Array.isArray(r.league_seasons) || r.league_seasons.length>512) return false
  const seen=new Set<string>(); let base=0, score=0
  for(const p of r.league_seasons){
    if(!p || typeof p.league!=='string' || !/^[a-z0-9.]+$/.test(p.league) || p.league.includes('..') ||
       typeof p.season!=='string' || !/^\d{4}-\d{4}$/.test(p.season) ||
       !Number.isSafeInteger(p.matches)||p.matches<=0 || (p.source!=='base'&&p.source!=='score_only')) return false
    const key=p.league+':'+p.season
    if(seen.has(key))return false
    seen.add(key)
    if(p.source==='base')base+=p.matches
    else score+=p.matches
  }
  return base===r.base_matches && score===r.additional_score_matches
}
export function HistoricalScope(){
  const [data,setData]=useState<Scope|null>(null)
  const [state,setState]=useState<'loading'|'unavailable'|'ready'>('loading')
  const [league,setLeague]=useState('all')
  useEffect(()=>{
    let active=true
    const controller=new AbortController()
    const timeout=setTimeout(()=>controller.abort(),12000)
    fetch('/api/v1/v751/history-coverage',{cache:'no-store',signal:controller.signal})
      .then(r=>{if(!r.ok)throw Error('archive');return r.json()})
      .then((r:Scope)=>{if(active){if(valid(r)){setData(r);setState('ready')}else setState('unavailable')}})
      .catch(()=>{if(active)setState('unavailable')}).finally(()=>clearTimeout(timeout))
    return ()=>{active=false;clearTimeout(timeout);controller.abort()}
  },[])
  if(!data)return <p role="status" className="rounded-xl border p-3 text-xs text-muted-foreground">{state==='loading'?'Tarihsel manifest yükleniyor…':'Birleşik lig-sezon kapsamı doğrulanamadı.'}</p>
  const leagues=[...new Set(data.league_seasons.map(r=>r.league))].sort((a,b)=>label(a).localeCompare(label(b),'tr'))
  const rows=data.league_seasons.filter(r=>league==='all'||r.league===league)
  return <section data-v76-scope="" aria-label="Birleşik tarihsel arşiv" className="flex min-w-0 flex-col gap-3">
    <h2 className="text-sm font-semibold">Birleşik tarihsel arşiv · doğrulanmış manifest kapsamı</h2>
    <StatGrid cols={4}>
      <StatCard label="Toplam maç" value={fmt(data.total_matches)} hint={data.league_seasons.length+' lig-sezon bölümü'}/>
      <StatCard label="Temel arşiv" value={fmt(data.base_matches)} hint="Mevcut analiz kaynağı"/>
      <StatCard label="Ek skor arşivi" value={fmt(data.additional_score_matches)} hint="Araştırma · analize henüz bağlı değil"/>
      <StatCard label="Tam teknik veri" value={fmt(data.full_technical_matches)} hint="Yalnızca temel arşiv"/>
    </StatGrid>
    <Panel className="min-w-0">
      <PanelHeader title="Tüm ligler ve sezonlar" description="R2 manifest sayıları · ham veri ve model eğitimi kapalı"/>
      <div className="flex flex-wrap items-center gap-3 border-b p-3">
        <label className="flex flex-wrap items-center gap-2 text-xs">Lig
          <select aria-label="Arşiv ligi" value={league} onChange={e=>setLeague(e.target.value)} className="max-w-full rounded-md border bg-surface px-2 py-2 text-sm">
            <option value="all">Tüm ligler</option>{leagues.map(l=><option key={l} value={l}>{label(l)}</option>)}
          </select>
        </label>
        <span className="text-xs text-muted-foreground">{fmt(rows.reduce((n,r)=>n+r.matches,0))} maç · {rows.length} lig-sezon</span>
      </div>
      <div className="scroll-thin w-full min-w-0 overflow-x-auto">
        <table className="w-full min-w-[520px] text-sm">
          <thead><tr className="border-b text-left text-xs text-muted-foreground">{['Lig','Sezon','Maç','Kaynak / kapsam'].map(s=><th scope="col" key={s} className="px-3 py-2">{s}</th>)}</tr></thead>
          <tbody>{rows.map(r=><tr key={r.league+':'+r.season} data-v76-season-row="" className="border-b last:border-0">
            <td className="px-3 py-2 font-medium">{label(r.league)}</td><td className="px-3 py-2 font-mono text-xs">{r.season}</td><td className="px-3 py-2 font-mono">{fmt(r.matches)}</td>
            <td className="px-3 py-2 text-xs">{r.source==='base'?'Bzzoiro · temel arşiv':'OpenFootball · yalnızca skor'}</td>
          </tr>)}</tbody>
        </table>
      </div>
    </Panel>
    <p className="text-xs text-muted-foreground">Ek arşivde korner, kart ve hakem alanları yoktur. Manifest bütünlüğü bağımsız sonuç teyidi veya model eğitimi onayı değildir.</p>
  </section>
}
