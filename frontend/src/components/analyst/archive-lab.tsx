'use client'

import { analysisKey, loadAnalysis, saveAnalysis } from '@/lib/analysis-cache'
import { useEffect, useState } from 'react'
import { Panel, PanelHeader } from '@/components/ds/panel'
import { ConsensusHistory } from '@/components/match/consensus-history'
import type { Match } from '@/lib/data'
import type { Fixture } from '@/lib/paper-coupon'
import { watchFixtureOdds } from '@/lib/fixture-odds'
import { observations, marketSnapshot, type OddsHistory, type OddsObservation } from '@/lib/odds-history'
import { validSummary } from '@/lib/odds-list'

type Metric = {n:number; [key:string]:number}
export type Model = {
  id:string; day:string; teams:string[]; state:string; base:number; extra:number; cutoff:string; latest:string
  technical:string; eligible:number; sample:number[]; metrics:Record<string,Metric>[]
  power:({attack:number; defence:number; form:number; total:number}|null)[]
  season_model?:{probabilities:Record<string,number[]>;through:string[];sample:number[];reference:number}|null
  nearest_outcomes:number[]|null
  meetings?:{day:string;league:string;home:string;away:string;score:number[]}[]
  similar:{day:string;league:string;home:string;away:string;score:number[];distance:number}[]
  simulation:{trials:number;home_by_two?:number;away_by_two?:number; outcomes:number[]; goals:number[]; over15:number; over25:number; over35:number; btts:number; top:{score:number[];count:number}[]}|null
  benchmark:{n:number;hits:number[];brier:number[]|null}
}
const fields:Record<string,string> = {
  goals:'Gol',half_goals:'İlk yarı gol',second_goals:'İkinci yarı gol',
  corners:'Korner',half_corners:'İlk yarı korner',second_corners:'İkinci yarı korner',
  yellow:'Sarı kart',half_yellow:'İlk yarı sarı kart',second_yellow:'İkinci yarı sarı kart',
  red:'Kırmızı kart',half_red:'İlk yarı kırmızı kart',cards:'Sarı + kırmızı kart',
  shots:'Şut',half_shots:'İlk yarı şut',on_target:'İsabetli şut',half_on_target:'İlk yarı isabetli şut',
  fouls:'Faul',half_fouls:'İlk yarı faul',offsides:'Ofsayt',half_offsides:'İlk yarı ofsayt',
}
const fmt=(v:number)=>v.toLocaleString('tr-TR',{maximumFractionDigits:2})
const pct=(v:number)=>'%'+fmt(v*100)
const tabs=['Özet','Gol, korner ve kart','Benzer maçlar','Canlı ve oranlar','Model testi']
const select='min-w-0 rounded-md border bg-background px-2 py-2 text-xs'
const muted='text-xs leading-relaxed text-muted-foreground'

function SeasonCard({data}:{data:Model}){
  const m=data.season_model
  if(!m)return <p className={muted}>Sezon modeli için aynı turnuvada yeterli doğrulanmış geçmiş yok veya arşiv yükleniyor.</p>
  const labels:Record<string,string[]>={'1X2':['Ev','Beraberlik','Dep.'],BTTS:['Yok','Var']}
  return <section className="space-y-3 rounded-xl border border-primary/40 bg-primary/5 p-4">
    <div className="flex flex-wrap justify-between gap-2"><strong>V10 · Sezon modeli</strong><span className={muted}>{fmt(m.reference)} referans maçı</span></div>
    <p className={muted}>Aynı turnuvada hücum, savunma ve saha avantajı. Sezon modeli yukarıdaki filtrelerden bağımsızdır. Bu önizleme isabet kaydına eklenmez.</p>
    <div className="grid gap-2 sm:grid-cols-2">{data.teams.map((name,i)=><div key={i} className="rounded-lg border bg-background p-2"><b>{name}</b><p className={muted}>{m.sample[i]} maç · son skor {m.through[i]}</p></div>)}</div>
    {Object.entries(m.probabilities).map(([key,values])=><div key={key}>
      <h4 className="mb-1 text-xs font-semibold">{key==='1X2'?'Maç sonucu':key==='BTTS'?'Karşılıklı gol':key.slice(5).replace('.',',')+' gol'}</h4>
      <div className="flex gap-2">{values.map((v,i)=><div key={i} className="min-w-0 flex-1">
        <div className="flex flex-wrap justify-between gap-1 text-xs"><span>{(labels[key]??['Alt','Üst'])[i]}</span><b>{pct(v)}</b></div>
        <div className="mt-1 h-1.5 overflow-hidden rounded bg-muted"><div className="h-full bg-primary" style={{width:v*100+'%'}}/></div>
      </div>)}</div>
    </div>)}
  </section>
}

function Markets({match,history,model}:{match:Match;history?:OddsHistory;model:Model}) {
  const [points,setPoints]=useState<OddsObservation[]>([])
  const [message,setMessage]=useState('')
  const [alert,setAlert]=useState(false)
  const [previous,setPrevious]=useState('')
  const score=match.score?.join(' – ')??''
  useEffect(()=>{
    if(match && match.day!=='bugun' && match.day!=='yarin') return
    return watchFixtureOdds<Fixture>(match.iso,data=>{
      const row=data.matches.find(r=>r.id===match.id && r.home_team===match.home.name && r.away_team===match.away.name && !r.schedule_conflict)
      const s=validSummary(row?.odds_summary,match.kickoff)
      setPoints(s?s.distinct_polls>1?[s.first,s.latest]:[s.latest]:[])
      setMessage(data.odds_refresh==='LOADING'?'Oranlar kontrol ediliyor…':'')
    },()=>{setPoints([]);setMessage('Güncel oran alınamadı.')})
  },[match.id,match.day,match.iso,match.kickoff,match.home.name,match.away.name])
  const saved=observations(history,match.kickoff)
  const rows=[...new Map([...saved,...points].map(r=>[Date.parse(r.observed_at),r])).values()].sort((a,b)=>Date.parse(a.observed_at)-Date.parse(b.observed_at))
  const market=marketSnapshot(rows,'1x2',['1','X','2'])?.normalized
  const opening=rows.length>1?marketSnapshot([rows[0]],'1x2',['1','X','2'])?.normalized:null
  const changes=market&&opening&&rows[0].provider_last_polled_at!==rows[rows.length-1].provider_last_polled_at
    ?market.map((p,i)=>100*(p-opening[i])):[]
  const sim=model.simulation
  const diff=market&&sim?market.map((p,i)=>sim.outcomes[i]/sim.trials-p):[]
  const current=[score,rows.at(-1)?.odds.home_win,rows.at(-1)?.odds.draw,rows.at(-1)?.odds.away_win].join('|')
  return <div className="space-y-3">
    <div className="flex flex-wrap items-center justify-between gap-2">
      <strong>{match.status==='canli'?'Canlı':match.status==='tamamlandi'?'MS':match.time} {match.minute!=null && match.status==='canli'?match.minute+'′':''} {score} {match.ht && ' · İY '+match.ht.join(' – ')}</strong>
      {match.day!=='arsiv'&&<button className={select} onClick={()=>{setAlert(!alert);setPrevious(current)}}>{alert?'Uyarıyı kapat':'Skor ve oran değişimini bildir'}</button>}
    </div>
    {alert&&<p role="status" className="text-primary">{previous!==current?'Skor veya maç sonucu oranları güncellendi.':'Bu sekme açık kaldıkça değişiklikler burada gösterilir.'}</p>}
    {match.liveScoreStatus==='STALE'&&<p>Son kayıt güncel olmayabilir.</p>}
    {Object.entries(match.liveStats??{}).map(([k,v])=><div key={k} className="flex justify-between border-b py-1"><span>{fields[k]??k}</span><b>{v.join(' – ')}</b></div>)}
    {message&&<p>{message}</p>}
    {!!diff.length&&<div className="rounded-lg border p-3"><strong>Simülasyon ile piyasa farkı</strong>
      <p className={muted}>Marjı çıkarılmış son oranlara göre yüzde puan farkı. Sırasıyla 1, X ve 2.</p>
      <div className="mt-2 flex justify-between font-mono">{diff.map((d,i)=><span key={i}>{['1','X','2'][i]} · {d>0?'+':''}{fmt(d*100)}</span>)}</div>
    </div>}
    {!!changes.length&&<div className="rounded-lg border p-3">
      <b className={changes.some(v=>Math.abs(v)>=5)?'text-amber-400':''}>{changes.some(v=>Math.abs(v)>=5)?'Belirgin oran hareketi':'İlk ve son gözlem'}</b>
      <p className={muted}>Marj çıkarıldıktan sonra piyasa olasılığındaki değişim. Uyarı eşiği 5 yüzde puanı.</p>
      <div className="flex flex-wrap justify-between gap-2 py-1">{changes.map((v,i)=><span key={i}>{['1','X','2'][i]} · {v>0?'+':''}{fmt(v)} puan</span>)}</div>
    </div>}
    <ConsensusHistory rows={rows} range="all"/>
    <p className={muted}>Bzzoiro piyasa ortalamaları. Geçici gözlemler sunucu yeniden başladığında silinebilir. Tek gözlemden değişim çıkarılmaz.</p>
  </div>
}

function Summary({data:d}:{data:Model}) {
  const sim=d.simulation
  const leader=sim?sim.outcomes.indexOf(Math.max(...sim.outcomes)):0
  const result=[d.teams[0]+' galibiyeti','beraberlik',d.teams[1]+' galibiyeti']
  return <div className="space-y-4">
    <div className="grid gap-3 sm:grid-cols-2">{d.power.map((p,i)=><div key={i} className="rounded-xl border bg-surface/50 p-4">
      <div className="flex items-center justify-between gap-2"><span className="font-medium">{d.teams[i]}</span><b className="text-xl text-primary">{p?p.total+'/100':'—'}</b></div>
      <div className={muted}>{d.sample[i]} maç {p?'· Hücum '+p.attack+' · Savunma '+p.defence+' · Form '+p.form:'· Yetersiz veri'}</div>
      {p&&<div className="mt-3 h-1.5 rounded bg-muted"><div className="h-full rounded bg-primary" style={{width:p.total+'%'}}/></div>}
    </div>)}</div>
    {sim?<><h3 className="font-semibold">10.000 skor simülasyonu</h3>
      <div className="grid grid-cols-3 gap-2">{sim.outcomes.map((v,i)=><div key={i} className={'rounded-lg border p-3 '+(i===leader?'border-primary/50 bg-primary/10':'')}><div className={muted}>{['Ev','Beraberlik','Dep.'][i]}</div><b className="font-mono text-base">{pct(v/sim.trials)}</b></div>)}</div>
      <div className="flex flex-wrap gap-4"><span>2,5 üst <b>{pct(sim.over25/sim.trials)}</b></span><span>Karşılıklı gol <b>{pct(sim.btts/sim.trials)}</b></span></div>
      <div className="rounded-lg border-l-2 border-primary bg-primary/5 p-4 leading-relaxed">
        <h3 className="mb-1 font-semibold">Model yorumu</h3>
        En sık görülen sonuç {result[leader]} ({pct(sim.outcomes[leader]/sim.trials)}). {d.nearest_outcomes&&<>Benzer {d.similar.length} maçta aynı sonuç {pct(d.nearest_outcomes[leader])} oranında görüldü. </>}
        {sim.outcomes[leader]<5000?'Bu sonuç denemelerin yarısına ulaşmadı. ':''}
        Modelin gol ortalamaları ev sahibi için {fmt(sim.goals[0])}, deplasman için {fmt(sim.goals[1])}.
        {d.metrics.map((m,i)=>m.half_goals?.over0!=null?<p key={i}>{d.teams[i]} takımının devre skoru bilinen {m.half_goals.n} maçının {pct(m.half_goals.over0)}’inde ilk yarıda gol oldu.</p>:null)}
      </div>
      {sim.top.map(r=><div key={r.score.join()} className="flex items-center gap-3 font-mono text-xs"><span>{r.score.join(' – ')}</span><div className="h-2 flex-1 rounded bg-muted"><div className="h-full rounded bg-primary/80" style={{width:100*r.count/sim.top[0].count+'%'}}/></div><span>{pct(r.count/sim.trials)}</span></div>)}
    </>:<p>Simülasyon için her takımın en az 5 maçı gerekiyor. Kapsamı veya saha filtresini genişletin.</p>}
    <details className="rounded-lg border p-3 text-xs">
      <summary className="cursor-pointer font-semibold">İkili rekabet · son 10 karşılaşma</summary>
      {d.meetings?.length?d.meetings.map((r,i)=><div key={i} className="flex items-center justify-between gap-2 border-t py-2"><span>{r.day} · {r.home} – {r.away}</span><b className="shrink-0">{r.score.join(' – ')}</b></div>):<p className={muted}>Seçili turnuva kapsamında kayıt yok.</p>}
    </details>
    <details className={muted}><summary className="cursor-pointer">Hesaplama yöntemi</summary>Güç puanında form %40, hücum ve savunma %30 ağırlıklı. Hücum ve savunma maç başına 3 gol ölçeğinde. Poisson simülasyonu takımın attığı ve rakibin yediği gollerin ortalamasını kullanır. En az 5 benzer maç varsa bunların gol ortalaması %20 ağırlık alır. Yorum bu sonuçlardan kurallarla üretilir. Bu deneysel çalışma kayıtlı tahminleri değiştirmez.</details>
  </div>
}

function Technical({data:d}:{data:Model}){
  const [mode,setMode]=useState('total')
  return <div className="space-y-3">
    <select aria-label="İstatistik türü" className={select} value={mode} onChange={e=>setMode(e.target.value)}>
      <option value="total">Maç toplamı</option><option value="own">Takım</option><option value="against">Rakip</option><option value="over">Eşik yüzdeleri</option>
    </select>
    <p className={muted}>Parantez içindeki sayı, o veri için kayıtlı maç sayısıdır. 5 gözlemin altında ortalama ve yüzde gösterilmez.</p>
    <table className="w-full table-fixed text-xs"><thead><tr><th className="w-2/5 text-left">Metrik</th>{d.teams.map(t=><th className="break-words text-right" key={t}>{t}</th>)}</tr></thead>
    <tbody>{Object.entries(fields).flatMap(([k,label])=>{
      const ms=d.metrics.map(m=>m[k])
      const keys=mode==='over'?[...new Set(ms.flatMap(m=>Object.keys(m??{}).filter(x=>x.startsWith('over')||x==='both'&&k.includes('goals'))))]:[mode]
      return keys.map(key=><tr key={k+key} className="border-t"><td className="py-2.5">{label}{mode==='over'?(key==='both'?' · KG var':' · '+key.slice(4)+',5 üst'):''}</td>{ms.map((m,i)=><td key={i} className="text-right font-mono">{m?.[key]==null?'—':mode==='over'?pct(m[key]):fmt(m[key])} <span className="text-muted-foreground">({m?.n??0})</span></td>)}</tr>)
    })}</tbody></table>
  </div>
}

export function useArchiveModel(match:Match|undefined,size:string,venue:string){
  const [scope,setScope]=useState('all')
  const [data,setData]=useState<{path:string;value:Model;cached?:boolean}>()
  const [failed,fail]=useState(false)
  const [attempt,retry]=useState(0)
  const query=new URLSearchParams({size,venue,competition:scope})
  if(match && match.day!=='arsiv')query.set('day',match.iso)
  const path='/api/v1/local-archive/'+encodeURIComponent(match?.id??"")+'/insights?'+query
  useEffect(()=>{
    if(!match)return
    const cacheKey = analysisKey(match, path)
    const cached = attempt===0 && loadAnalysis<Model>(cacheKey, m =>
      m.id === match.id && m.day === match.iso && m.teams[0] === match.home.name &&
      m.teams[1] === match.away.name && m.state === 'READY' && m.technical === 'IDLE' &&
      m.metrics.length === 2 && m.power.length === 2 && m.sample.length === 2)
    if (cached) {
      setData({path,value:cached,cached:true})
      fail(false)
      return
    }
    let active=true, timer:number|undefined
    const abort=new AbortController()
    let failures=0, polls=0
    // Keep the last verified model visible during refresh and network retries.
    setData(prev=>prev?.path===path?prev:undefined)
    fail(false)
    async function poll(){
      if(document.hidden){timer=window.setTimeout(poll,15000);return}
      try{
        const res=await fetch(path,{cache:'no-store',signal:AbortSignal.any([abort.signal,AbortSignal.timeout(35000)])})
        if(!res.ok)throw Error()
        const d:Model=await res.json()
        if(!active)return
        if(!match||d.id!==match.id||d.day!==match.iso||d.teams[0]!==match.home.name||d.teams[1]!==match.away.name||d.state==='ERROR')throw Error()
        failures=0
        setData({path,value:d})
        if(['LOADING','EXPANDING'].includes(d.state)||d.technical==='LOADING'){
          timer=window.setTimeout(poll,++polls>18?15000:d.base?4500:2000)
        } else {
          if (d.state === 'READY' && d.technical === 'IDLE' && d.simulation &&
              d.metrics?.length === 2 && d.metrics.every(m => m.corners?.n >= 5 && m.cards?.n >= 5 && m.half_corners?.n >= 5 && m.half_goals?.n >= 5))
            saveAnalysis(cacheKey,match.kickoff,d)
        }
      }catch{
        if(!active)return
        if(++failures<3)timer=window.setTimeout(poll,failures*4000)
        else fail(true)
      }
    }
    void poll()
    return ()=>{active=false;abort.abort();window.clearTimeout(timer)}
  },[path,attempt,match?.home.name,match?.away.name,match?.id,match?.iso,match?.kickoff,match?.leagueKey])
  const d=match && data?.path===path && data.value.metrics && data.value.day===match.iso &&
    data.value.teams[0]===match.home.name && data.value.teams[1]===match.away.name ? data.value : undefined
  return {d,scope,setScope,failed,retry,cached:!!d && data?.cached===true}
}

export function ArchiveLab({match,history,size,venue,changeSize,changeVenue,archive}:{archive:ReturnType<typeof useArchiveModel>;match:Match;history?:OddsHistory;size:string;venue:string;changeSize:(v:string)=>void;changeVenue:(v:string)=>void}){
  const [tab,setTab]=useState(0)
  const {d,scope,setScope,failed,retry}=archive
  return <Panel data-archive-lab="">
    <PanelHeader title="Arşiv analizi" description={d?fmt(d.base+d.extra)+' maç tarandı · Takım arşivi '+d.latest+' tarihine kadar':'Doğrulanmış maç geçmişi'}
      action={<div className="flex flex-wrap gap-2">
        <select className={select} value={scope} aria-label="Turnuva kapsamı" onChange={e=>setScope(e.target.value)}><option value="all">Tüm turnuvalar</option><option value="same">Aynı turnuva</option></select>
        <select className={select} value={size} aria-label="Geçmiş maç sayısı" onChange={e=>changeSize(e.target.value)}>{['5','10','20'].map(n=><option key={n} value={n}>Son {n}</option>)}</select>
        <select className={select} value={venue} aria-label="Saha seçimi" onChange={e=>changeVenue(e.target.value)}><option value="all">Genel</option><option value="home">İç saha</option><option value="away">Deplasman</option></select>
      </div>}/>
    <div className="space-y-4 p-4 text-sm">
      {failed?<button className={select} onClick={()=>retry(n=>n+1)}>Analiz yenilenemedi · Tekrar dene</button>:!d?<p role="status">Arşiv doğrulanıyor…</p>:null}
      {d&&<>
        <div className="flex flex-wrap gap-1">{tabs.map((t,i)=><button key={t} aria-pressed={tab===i} onClick={()=>setTab(i)} className={'rounded-lg px-3 py-2 text-xs font-medium '+(tab===i?'bg-primary text-primary-foreground':'hover:bg-muted')}>{t}</button>)}</div>
        <p className={muted}>Takım profili için {fmt(d.base)} kimlikli maç, benzerlik ve model testi için ayrıca {fmt(d.extra)} skor kaydı tarandı. {d.cutoff} ve sonrası dışarıda.
        {!failed && (d.state==='EXPANDING'?' Ek skor arşivi yükleniyor…':d.state!=='READY'?' Ek skor arşivi kullanılamadı.':'')}
        {!failed && (d.technical==='LOADING'?' Devre ve maç istatistikleri tamamlanıyor…':d.technical!=='IDLE'?' Ek istatistiklere erişim sınırlı.':'')}</p>
        {tab===0&&<><SeasonCard data={d}/><Summary data={d}/></>}
        {tab===1&&<Technical data={d}/>}
        {tab===2&&<div className="space-y-3">
          <b>{fmt(d.eligible)} aday · {d.similar.length} benzer maç</b>
          <p className={muted}>En yakın komşular, maç öncesi son 5 karşılaşmanın atılan gol, yenilen gol ve puan toplamlarına göre seçilir. Aynı turnuvaya öncelik verilir. Küçük mesafe daha yakın profil demektir.</p>
          {d.nearest_outcomes&&<p>Ev / Beraberlik / Dep. · {d.nearest_outcomes.map(pct).join(' / ')}</p>}
          {!d.similar.length&&<p>Yeterli geçmiş bulunamadı.</p>}
          <div className="max-h-96 overflow-y-auto">{d.similar.map((s,i)=><div key={i} className="grid grid-cols-[1fr_auto] gap-2 border-b py-2 text-xs"><div>{s.home} – {s.away}<div className={muted}>{s.day} · {s.league} · Mesafe {fmt(s.distance)}</div></div><b>{s.score.join(' – ')}</b></div>)}</div>
        </div>}
        {tab===3&&<Markets match={match} history={history} model={d}/>}
        {tab===4&&<div className="space-y-2">
          <h3 className="font-semibold">{match.league} · {fmt(d.benchmark.n)} geçmiş maç</h3>
          {d.benchmark.brier?d.benchmark.brier.map((v,i)=><div key={i} className="flex flex-wrap justify-between gap-2 border-b py-2"><b>{i?'Turnuva sonuç dağılımı':'Son 5 maç · Poisson'}</b><span>{fmt(d.benchmark.hits[i])} doğru · {pct(d.benchmark.hits[i]/d.benchmark.n)} · Brier {v.toFixed(4)}</span></div>):'Yetersiz veri'}
          <p className={muted}>İki yöntem de aynı geçmiş maçlar üzerinde tarih sırasıyla ölçülür. Brier puanı küçüldükçe olasılık hatası azalır. Bu karşılaştırma, kayıtlı tahmin performansından ve benzer maç katkılı simülasyondan ayrıdır.</p>
        </div>}
      </>}
    </div>
  </Panel>
}
