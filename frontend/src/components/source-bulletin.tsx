"use client";

import { useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { CalendarDays, Clock3, Grid2X2, List, RefreshCw, Search, ShieldCheck, Trophy } from "lucide-react";
import { formatMatchTime, istanbulDay, statusLabel } from "@/lib/matches";
import { R2DailyBulletin } from "./r2-daily-bulletin";

type Fixture = {
 id:string; provider_match_id:string; league_id:string; league_name:string;
 home_team:string; away_team:string; start_time:string; status:string;
 score:[number,number]|null; source:string;
};
type Bulletin = {
 matches:Fixture[]; available_leagues:string[];
 failures:{league_id:string;reason:string}[];
 window_start:string; window_end:string; last_observed_at:string;
 live_guaranteed:boolean;
};
const LEAGUES = [
 {id:"all",name:"Tümü",short:"Tüm ligler",tone:"all"},
 {id:"de.bl1",name:"Bundesliga",short:"Bundesliga",tone:"bundesliga"},
 {id:"uefa.cl",name:"Şampiyonlar Ligi",short:"Şampiyonlar Ligi",tone:"champions"},
 {id:"uefa.el",name:"Avrupa Ligi",short:"Avrupa Ligi",tone:"europa"},
 {id:"uefa.ecl",name:"Konferans Ligi",short:"Konferans Ligi",tone:"conference"},
] as const;
const LIMIT=40;
const isFinished=(status:string)=>["FINISHED","FT","FINAL","COMPLETED"].includes(status.toUpperCase());
const isLive=(status:string)=>["LIVE","IN_PROGRESS","IN_PLAY","HT","PAUSED"].includes(status.toUpperCase());
const isScheduled=(status:string)=>["SCHEDULED","NS","NOT_STARTED"].includes(status.toUpperCase());
const leagueTone=(id:string)=>LEAGUES.find(x=>x.id===id)?.tone??"other";
const scoreText=(score:unknown)=>Array.isArray(score)&&score.length===2&&score.every(x=>Number.isSafeInteger(x)&&x>=0)?score[0]+" – "+score[1]:"—";

export type SourceBulletinMode = "live" | "scheduled" | "finished";
export function SourceBulletin({variant="full",statusMode}:{variant?:"full"|"home";statusMode?:SourceBulletinMode}) {
 const [data,setData]=useState<Bulletin|null>(null);
 const [error,setError]=useState("");
 const [version,setVersion]=useState(0);
 const [league,setLeague]=useState("all");
 const [statusFilter,setStatusFilter]=useState("upcoming");
 const status=statusMode??statusFilter;
 const [day,setDay]=useState("");
 const [query,setQuery]=useState("");
 const [today,setToday]=useState("");
 const [view,setView]=useState<"cards"|"table">("cards");
 const availableLeagues=LEAGUES.filter(item=>item.id==="all"||data?.available_leagues.includes(item.id));
 const activeLeague=availableLeagues.some(item=>item.id===league)?league:"all";
 useEffect(()=>{
  const update=()=>setToday(istanbulDay(new Date()));
  update();const interval=setInterval(update,60000);return()=>clearInterval(interval);
 },[]);
 useEffect(()=>{
  const controller=new AbortController();
  setError("");
  fetch("/api/v1/source-bulletin",{signal:controller.signal,cache:"no-store"})
   .then(async response=>{
    if(!response.ok)throw new Error("Kaynak bültenine erişilemedi");
    return response.json() as Promise<Bulletin>;
   })
   .then(value=>{
    if(!Array.isArray(value.matches)||!Array.isArray(value.failures)||
     !Array.isArray(value.available_leagues)||value.matches.length>200||
     value.matches.some(row=>!row||typeof row.home_team!=="string"||
      typeof row.away_team!=="string"||typeof row.start_time!=="string"||
      typeof row.league_id!=="string"||typeof row.status!=="string"))throw new Error("Kaynak yanıtı doğrulanamadı");
    if(!controller.signal.aborted)setData(value);
   })
   .catch(reason=>{if(!controller.signal.aborted)setError(reason instanceof Error?reason.message:"Kaynak hatası");});
  return()=>controller.abort();
 },[version]);

 const summary=useMemo(()=>{
  const all=data?.matches??[];
  return {
   live:all.filter(row=>isLive(row.status)&&istanbulDay(row.start_time)===today).length,
   todayUpcoming:all.filter(row=>isScheduled(row.status)&&istanbulDay(row.start_time)===today).length,
   future:all.filter(row=>isScheduled(row.status)&&istanbulDay(row.start_time)>today).length,
  };
 },[data,today]);
 const shown=useMemo(()=>{
  const needle=query.trim().toLocaleLowerCase("tr-TR");
  const rows=(data?.matches??[]).filter(match=>{
   const matchDay=istanbulDay(match.start_time);
   if(activeLeague!=="all"&&match.league_id!==activeLeague)return false;
   if(day&&matchDay!==day)return false;
   if(needle&&!(match.home_team+" "+match.away_team).toLocaleLowerCase("tr-TR").includes(needle))return false;
   if(status==="live")return isLive(match.status);
   if(status==="scheduled")return isScheduled(match.status)&&matchDay>=today;
   if(status==="finished")return isFinished(match.status);
   if(status==="upcoming")return matchDay>=today&&(isLive(match.status)||isScheduled(match.status));
   return true;
  });
  rows.sort((a,b)=>{
   if(status==="upcoming"||status==="live") {
    const live=Number(isLive(b.status))-Number(isLive(a.status));
    if(live)return live;
   }
   return a.start_time.localeCompare(b.start_time);
  });
  return rows.slice(0,LIMIT);
 },[data,day,activeLeague,query,status,today]);
 const failedLeagues=data?.failures.map(row=>LEAGUES.find(item=>item.id===row.league_id)?.short??row.league_id).join(", ");
 const clear=()=>{setLeague("all");setStatusFilter("upcoming");setDay("");setQuery("");};
 return <>
  {(!statusMode || statusMode==="scheduled") && <R2DailyBulletin />}
  <section className="card match-list-panel fixture-bulletin" aria-label="Günlük ve yaklaşan futbol maçları">
  <header className="fixture-bulletin-header">
   <div className="fixture-bulletin-title"><span className="fixture-bulletin-eyebrow"><Trophy size={14} aria-hidden="true"/> MA-ANALİZ / MAÇ BÜLTENİ</span>
    <h2>{variant==="home"?"Bugün ve yaklaşan maçlar":statusMode==="live"?"Canlı karşılaşmalar":statusMode==="finished"?"Tamamlanan karşılaşmalar":statusMode==="scheduled"?"Yaklaşan karşılaşmalar":"Canlı ve yaklaşan maçlar"}</h2>
    <p>Turnuvaya göre ayrılmış maç kartları · OpenLigaDB kaynak bülteni · Türkiye saati</p>
   </div>
   <button className="fixture-bulletin-refresh" type="button" onClick={()=>setVersion(n=>n+1)}><RefreshCw size={16} aria-hidden="true"/> Yenile</button>
  </header>
  <div className="fixture-bulletin-stats" role="group" aria-label="Kaynak bülteni özeti">
   <div><span className="fixture-stat-dot fixture-dot-live"/><small>Bugün canlı</small><strong>{data?summary.live:"—"}</strong></div>
   <div><span className="fixture-stat-dot fixture-dot-today"/><small>Bugün planlanan</small><strong>{data?summary.todayUpcoming:"—"}</strong></div>
   <div><span className="fixture-stat-dot fixture-dot-future"/><small>İleri tarihli</small><strong>{data?summary.future:"—"}</strong></div>
  </div>
  <div className="fixture-bulletin-filters">
   <div className="fixture-filter-heading"><strong>Lig / kupa</strong><span>Renkli lig kartlarından seçim yap</span></div>
   <div className="fixture-league-choices" role="group" aria-label="Kaynak lig filtresi">
    {availableLeagues.map(item=><button type="button" key={item.id} onClick={()=>setLeague(item.id)} aria-pressed={activeLeague===item.id}
      className={"fixture-league-choice fixture-tone-"+item.tone+(activeLeague===item.id?" is-selected":"")}>
      <span className="fixture-league-dot" aria-hidden="true"/><span>{item.name}</span>
    </button>)}
   </div>
   <div className={"fixture-bulletin-fields"+(statusMode?" is-tabbed":"")}>
    {!statusMode&&<label><span>Maç durumu</span><select aria-label="Maç durumu filtresi" value={status} onChange={e=>setStatusFilter(e.target.value)}>
     <option value="upcoming">Canlı ve oynanacak</option><option value="live">Sadece canlı</option><option value="scheduled">Oynanacak</option><option value="finished">Tamamlanan</option><option value="all">Tüm durumlar</option>
    </select></label>}
    <label><span>Tarih · TSİ</span><input aria-label="Maç tarihi filtresi" type="date" value={day}
     min={data?.window_start} max={data?.window_end} onChange={e=>setDay(e.target.value)}/></label>
    <label className="fixture-team-search"><span>Takım ara</span><span className="fixture-search-wrap"><Search size={16} aria-hidden="true"/>
     <input aria-label="Takım ara" value={query} maxLength={80} placeholder="Örn. Bayern München" onChange={e=>setQuery(e.target.value)}/></span></label>
    {(day||query||league!=="all"||(!statusMode&&status!=="upcoming"))&&<button className="fixture-reset" type="button" onClick={clear}>Filtreleri sıfırla</button>}
   </div>
  </div>
  {error?<div className="fixture-bulletin-empty" role="alert"><strong>Veri kaynağına bağlanılamadı</strong>
   <p>{error}. Hiçbir maç veya sonuç uydurulmadı.</p></div>:
   !data?<div className="fixture-bulletin-empty" role="status"><Clock3 size={23} aria-hidden="true"/><strong>Güncel fikstür okunuyor…</strong></div>:
   <div className="fixture-bulletin-results">
    <div className="fixture-results-heading"><div><strong>{shown.length} karşılaşma</strong><span>{status==="upcoming"?"Geçmiş maçlar bu görünümde gizli. ":""}Sonuç ve saatler yalnız kaynak yanıtından.</span></div>
     <div className="fixture-view-switch" role="group" aria-label="Maç gösterimi">
      <button type="button" aria-label="Kart görünümü" aria-pressed={view==="cards"} className={view==="cards"?"is-selected":""} onClick={()=>setView("cards")}><Grid2X2 size={16} aria-hidden="true"/> Kartlar</button>
      <button type="button" aria-label="Liste görünümü" aria-pressed={view==="table"} className={view==="table"?"is-selected":""} onClick={()=>setView("table")}><List size={16} aria-hidden="true"/> Liste</button>
     </div>
    </div>
    {data.failures.length>0&&<p className="fixture-bulletin-warning" role="alert">Bazı kaynaklar okunamadı: {failedLeagues}. Bu liglerde sıfır maç olduğu anlamına gelmez.</p>}
    {shown.length===0?<div className="fixture-bulletin-empty"><CalendarDays size={24} aria-hidden="true"/><strong>Seçilen filtrelerde maç bulunamadı</strong>
     <p>{statusMode==="live"?"Mevcut kaynak penceresinde canlı durum bildirilen maç yok. Bu, bugün hiç maç olmadığı anlamına gelmez.":statusMode==="finished"?"Kaynağın mevcut penceresinde tamamlanan maç yok. Doğrulanmış sonuçlar için aşağıdaki SQL/R2 bölümünü veya arşivi incele.":<>Filtreleri değiştir veya <Link href="/europe">Avrupa kupaları takviminden</Link> başka bir tarih seç.</>}</p></div>:
     view==="cards"?<div className="fixture-card-grid" aria-label="Maç kartları">
      {shown.map(match=>{
       const tone=leagueTone(match.league_id);
       const finished=isFinished(match.status);
       const live=isLive(match.status);
       const kickoff=Number.isFinite(Date.parse(match.start_time))?formatMatchTime(match.start_time):"Saat bilgisi yok";
       return <article className={"fixture-match-card fixture-tone-"+tone} key={match.id}>
        <div className="fixture-card-top">
         <span className="fixture-league-tag"><span className="fixture-league-dot" aria-hidden="true"/>{match.league_name}</span>
         <span className={"fixture-match-status"+(live?" is-live":finished?" is-finished":"")}>{live?<span className="fixture-status-pulse" aria-hidden="true"/>:null}{statusLabel(match.status)}</span>
        </div>
        <div className="fixture-card-date"><Clock3 size={14} aria-hidden="true"/>{kickoff}</div>
        <div className="fixture-match-body">
         <div className="fixture-team-names"><strong>{match.home_team}</strong><span>VS</span><strong>{match.away_team}</strong></div>
         <div className="fixture-score" aria-label={finished||live?"Kaynak skoru":"Maç skoru henüz yok"}>{scoreText(match.score)}</div>
        </div>
        <div className="fixture-card-footer"><span><ShieldCheck size={13} aria-hidden="true"/> Kaynak bülteni</span><span>{finished?"Kaynak sonucu":"Oran verisi yok"}</span></div>
       </article>;
      })}
     </div>:
     <div className="records-scroll source-fixtures-scroll" tabIndex={0} role="region" aria-label="Kaynak futbol maçları">
      <table className="records-table source-fixtures-table"><thead><tr><th>Tarih · TSİ</th><th>Turnuva</th><th>Karşılaşma</th><th>Durum</th><th>Skor</th></tr></thead>
       <tbody>{shown.map(match=><tr key={match.id}>
        <td data-label="Tarih · TSİ">{formatMatchTime(match.start_time)}</td><td data-label="Turnuva">{match.league_name}</td>
        <td data-label="Karşılaşma">{match.home_team} – {match.away_team}</td>
        <td data-label="Durum">{statusLabel(match.status)}</td><td data-label="Skor">{scoreText(match.score)}</td>
       </tr>)}</tbody>
      </table>
     </div>}
   </div>}
  <footer className="fixture-bulletin-footer">
   <span>Son kaynak gözlemi: {data?formatMatchTime(data.last_observed_at):"—"} · Kaynak penceresi: {data?.matches.length??"—"} karşılaşma.</span>
   <span>15 dakika kaynak önbelleği · anlık yayın garantisi yok · SQL/R2 arşivi veya doğrulanmış oran değildir.</span>
  </footer>
 </section></>;
}
