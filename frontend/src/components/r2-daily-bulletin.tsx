"use client";

import { useEffect, useId, useMemo, useState } from "react";
import Link from "next/link";
import { CalendarDays, RefreshCw, ShieldCheck } from "lucide-react";
import { archiveHref } from "@/lib/archive-scope";
import { dailyAnalysisHref, validDay } from "@/lib/daily-analysis-link";
import { BulletinPrediction, inPredictionWindow, useBulletinPredictions } from "./bulletin-prediction";
import { istanbulDay } from "@/lib/matches";

type Row = {id:string; league_id:string; league_name:string; home_team:string; away_team:string; date:string;
 kickoff_time:null; status:string; score:[number,number]|null; source:string; verification:string};
type Report = {day:string; season:string; matches:Row[]; failures:{league_id:string;reason:string}[];
 blocked_leagues:{league_id:string;reason:string}[];live_guaranteed:boolean;kickoff_time_available:boolean};
const LEAGUES = [
 {id:"all",label:"Tümü"}, {id:"de.bl1",label:"Bundesliga"},
 {id:"en.pl",label:"Premier League"}, {id:"es.1",label:"La Liga"},
 {id:"it.1",label:"Serie A"}, {id:"fr.1",label:"Ligue 1"},
 {id:"be.1",label:"Belçika Pro League"}, {id:"tr.1",label:"Süper Lig"},
] as const;
const MIN_DAY="2024-07-01";
const shiftDay=(day:string,offset:number)=>new Date(Date.parse(day)+offset*86400000).toISOString().slice(0,10);
export function R2DailyBulletin({initialLeague, initialDay}: {initialLeague?: string; initialDay?: string} = {}) {
 const dateId=useId();
 const [today,setToday]=useState("");
 const [day,setDay]=useState("");
 const [league,setLeague]=useState(LEAGUES.find(item=>item.id===initialLeague)?.id??"all");
 const [version,setVersion]=useState(0);
 const [data,setData]=useState<Report|null>(null);
 const [loading,setLoading]=useState(true);
 const [error,setError]=useState("");
 useEffect(()=>{const t=istanbulDay(new Date());setToday(t);setDay(initialDay && validDay(initialDay)?initialDay:t);},[initialDay]);
 useEffect(()=>{
  if(!today||!validDay(day))return;
  const controller=new AbortController();
  setLoading(true);setError("");setData(null);
  fetch("/api/v1/archive/r2/daily-fixtures?"+new URLSearchParams({day}),{signal:controller.signal,cache:"no-store"})
   .then(async response=>{
    if(!response.ok)throw new Error(response.status===422?"Bu tarih için desteklenen R2 sezonu yok":"Doğrulanmış R2 günlük fikstürüne erişilemedi");
    return response.json() as Promise<Report>;
   })
   .then(report=>{
    if(!Array.isArray(report.matches)||!Array.isArray(report.failures)||!Array.isArray(report.blocked_leagues)
      ||report.matches.length>200||report.matches.some(x=>typeof x.id!=="string"||typeof x.date!=="string"))throw new Error("Arşiv yanıtı geçersiz");
    if(!controller.signal.aborted)setData(report);
   })
   .catch(reason=>{if(!controller.signal.aborted)setError(reason instanceof Error?reason.message:"Arşiv hatası");})
   .finally(()=>{if(!controller.signal.aborted)setLoading(false);});
  return ()=>controller.abort();
 },[day,today,version]);
 const selected=useMemo(()=>data?.matches.filter(x=>league==="all"||x.league_id===league)??[],[data,league]);
 const predictionWindow=inPredictionWindow(day,today);
 const predictions=useBulletinPredictions(predictionWindow && selected.some(row=>row.date===day)?[day]:[],version);
 const blocked=(data?.blocked_leagues??[]).some(item=>item.reason==="BLOCKED_SOURCE_LICENSE" && (league==="all"||item.league_id===league));
 const failures=(data?.failures??[]).filter(x=>league==="all"||x.league_id===league);
 const max=today?shiftDay(today,14):undefined;
 return <section className="mt-6 rounded-2xl border border-slate-200 bg-white p-4 shadow-sm md:p-6" aria-label="Yedi lig günlük R2 fikstürü">
  <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
   <div><h3 className="text-lg font-bold text-slate-900">7 Lig · Günlük maçlar</h3>
    <p className="mt-1 text-xs text-slate-600">Doğrulanmış R2 kaynak fikstürleri · tarih bazlı · canlı skor veya kesin başlama saati değildir.</p></div>
   <div className="flex flex-wrap items-center gap-2"><label htmlFor={dateId} className="text-xs text-slate-600">Tarih (TSİ)</label>
    <input id={dateId} type="date" aria-label="R2 günlük maç tarihi" value={day} min={MIN_DAY} max={max} onChange={e=>setDay(e.target.value)} className="rounded-lg border border-slate-300 bg-white p-2 text-sm text-slate-900"/>
    <button type="button" disabled={!validDay(day)||day<=MIN_DAY} onClick={()=>setDay(shiftDay(day,-1))} className="rounded-lg border border-slate-300 px-2 py-2 text-xs">Önceki gün</button>
    <button type="button" onClick={()=>setDay(today)} className="rounded-lg border border-slate-300 px-2 py-2 text-xs">Bugün</button>
    <button type="button" disabled={!validDay(day)||!max||day>=max} onClick={()=>setDay(shiftDay(day,1))} className="rounded-lg border border-slate-300 px-2 py-2 text-xs">Sonraki gün</button>
    <button type="button" aria-label="R2 günlük maçlarını yenile" onClick={()=>setVersion(n=>n+1)} className="rounded-lg border border-slate-300 p-2"><RefreshCw size={16}/></button>
   </div>
  </div>
  <div className="mb-4 flex flex-wrap gap-2" role="group" aria-label="R2 günlük lig seçimi">
   {LEAGUES.map(l=><button key={l.id} type="button" onClick={()=>setLeague(l.id)} aria-pressed={league===l.id}
    className={"rounded-full border px-3 py-2 text-xs font-semibold transition-colors "+(league===l.id?"border-red-700 bg-red-50 text-red-800":"border-slate-200 bg-white text-slate-700 hover:border-red-300")}>{l.label}</button>)}
  </div>
  {!validDay(day) && today?<p role="status" className="py-5 text-sm text-slate-600">Bir maç tarihi seçin.</p>:
   loading?<p role="status" className="py-5 text-sm text-slate-600">R2 günlük maçları okunuyor…</p>:
   error?<div role="alert" className="rounded-lg border border-amber-200 bg-amber-50 p-4 text-sm text-amber-900">{error}. Bu, maç olmadığı anlamına gelmez.</div>:
   <>
    {failures.length>0&&<p role="alert" className="mb-3 text-sm text-amber-800">Bazı liglerin R2 verisi okunamadı: {failures.map(x=>LEAGUES.find(l=>l.id===x.league_id)?.label??x.league_id).join(", ")}.</p>}
    {blocked&&<p className="mb-3 rounded-lg bg-slate-50 p-3 text-xs text-slate-700">Süper Lig {data?.season} için kaynak/lisans engeli var. Daha eski bir tarih seçebilir veya <Link href={archiveHref("tr.1")} className="font-semibold text-red-700 underline">Süper Lig arşivine gidebilirsiniz</Link>.</p>}
    <p className="mb-3 text-xs text-slate-600">{selected.length} karşılaşma · {day} · saat bilgisi R2 arşivinde bulunmuyor</p>
    {selected.length===0?<div className="rounded-lg border border-dashed border-slate-200 p-5 text-sm text-slate-600">
      Bu tarih ve lig için okunabilen maç bulunamadı. Bu, maç oynanmadığının veya programlanmadığının kesin kanıtı değildir.
     </div>:
     <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
      {selected.map(m=><article key={m.id} className="relative min-w-0 rounded-xl border border-slate-200 p-4">
       <div className="mb-2 flex flex-wrap justify-between gap-2 text-xs text-slate-500"><span>{m.league_name}</span><span><CalendarDays size={12} className="inline"/> {m.date}</span></div>
       <div className="grid grid-cols-2 items-start gap-3">
        <strong className="min-w-0 break-words text-sm text-slate-900">{m.home_team} – {m.away_team}</strong>
        <BulletinPrediction response={predictions[m.date]} day={m.date} league={m.league_id}
         matchId={m.id} kickoff={m.kickoff_time} outsideWindow={!predictionWindow}/>
       </div>
       <div className="mt-2 flex items-center justify-between gap-2 text-xs text-slate-600"><span>{m.score?"Kaynak skoru: "+m.score.join("–"):"Saat/skor bildirilmedi"}</span>
        <span><ShieldCheck size={12} className="inline"/> R2</span></div>
       {data && <Link prefetch={false} className="mt-3 inline-block font-semibold text-red-700 underline after:absolute after:inset-0 after:rounded-xl"
        href={dailyAnalysisHref({league:m.league_id,season:data.season,day:m.date,home:m.home_team,away:m.away_team,matchId:m.id})}>Analiz Et</Link>}
      </article>)}
     </div>}
   </>}
  <p className="mt-4 text-xs text-slate-500">R2 tarihli arşiv kayıtları. OpenLigaDB ayrı bir kaynaktır.</p>
 </section>;
}
