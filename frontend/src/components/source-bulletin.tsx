"use client";

import { useEffect, useMemo, useState } from "react";
import { MatchPicker } from "./analyst/legacy-picker";
import Link from "next/link";
import { CalendarDays, Clock3, Grid2X2, List, RefreshCw, Search, ShieldCheck, Trophy } from "lucide-react";
import { formatMatchTime, istanbulDay, statusLabel } from "@/lib/matches";
import { R2DailyBulletin } from "./r2-daily-bulletin";
import { archiveLeagues, archiveSeasons } from "@/lib/archive-scope";
import { dailyAnalysisHref, validDay, isCupLeague } from "@/lib/daily-analysis-link";

type Fixture = {
 id:string; provider_match_id:string; league_id:string; league_name:string;
 home_team:string; away_team:string; start_time:string|null; date?:string; status:string;
 score:[number,number]|null; source:string; analysisId?:string; sqlId?:string; scheduleConflict?:boolean;
};
type Bulletin = {
 matches:Fixture[]; available_leagues:string[];
 failures:{league_id:string;reason:string}[];
 window_start:string; window_end:string; last_observed_at:string;
 live_guaranteed:boolean;
};
type R2Bulletin = {day:string;days?:number;combined?:boolean;partition_matches?:number;
 sql_coverage?:{status:string;active_matches:number|null;linked_matches:number|null;unmatched_matches:number|null};matches:{id:string;league_id:string;league_name:string;
 home_team:string;away_team:string;date:string;kickoff_time:string|null;status:string;source?:string;score:[number,number]|null;sql_match_id?:string;schedule_conflict?:boolean}[];
 failures:{league_id:string;reason:string}[];blocked_leagues:{league_id:string;reason:string}[];};
const LEAGUES = [
 {id:"all",name:"Tümü",short:"Tüm ligler",tone:"all"},
 {id:"de.bl1",name:"Bundesliga",short:"Bundesliga",tone:"bundesliga"},
 {id:"en.pl",name:"Premier League",short:"Premier League",tone:"premier"},
 {id:"es.1",name:"La Liga",short:"La Liga",tone:"laliga"},
 {id:"it.1",name:"Serie A",short:"Serie A",tone:"seriea"},
 {id:"fr.1",name:"Ligue 1",short:"Ligue 1",tone:"ligue1"},
 {id:"be.1",name:"Belçika Pro League",short:"Belçika Pro League",tone:"belgium"},
 {id:"tr.1",name:"Süper Lig",short:"Süper Lig",tone:"superlig"},
 {id:"uefa.cl",name:"Şampiyonlar Ligi",short:"Şampiyonlar Ligi",tone:"champions"},
 {id:"uefa.el",name:"Avrupa Ligi",short:"Avrupa Ligi",tone:"europa"},
 {id:"uefa.ecl",name:"Konferans Ligi",short:"Konferans Ligi",tone:"conference"},
] as const;
const LIMIT=40;
const isFinished=(status:string)=>["FINISHED","FT","FINAL","COMPLETED"].includes(status.toUpperCase());
const isLive=(status:string)=>["LIVE","IN_PROGRESS","IN_PLAY","HT","PAUSED"].includes(status.toUpperCase());
const isScheduled=(status:string)=>["SCHEDULED","NS","NOT_STARTED","FIXTURE_ONLY"].includes(status.toUpperCase());
const matchDate=(match:Fixture)=>match.date??(match.start_time?istanbulDay(match.start_time):"");
const fixtureOnly=(match:Fixture)=>match.status==="FIXTURE_ONLY" || !match.start_time;
const bundesligaPair=(match:Pick<Fixture,"home_team"|"away_team">)=>[match.home_team,match.away_team].map(name=>{
 const normalized=name.normalize("NFKC").trim().toLowerCase().replace(/\s+/g," ");
 return normalized==="tsg hoffenheim"?"tsg 1899 hoffenheim":normalized;
}).join("|");
const scheduled=(match:Fixture, today:string, now:number)=>!match.scheduleConflict && !match.score &&
 isScheduled(match.status) && matchDate(match)>=today &&
 (match.start_time ? Date.parse(match.start_time)>now : matchDate(match)>today);
const leagueTone=(id:string)=>LEAGUES.find(x=>x.id===id)?.tone??"other";
const scoreText=(score:unknown)=>Array.isArray(score)&&score.length===2&&score.every(x=>Number.isSafeInteger(x)&&x>=0)?score[0]+" – "+score[1]:"—";
// Only reviewed domestic archive scopes get an analysis link. Source kickoff and R2
// date-only fixtures are distinct; no score, clock time or analysis is fabricated.
export function bulletinAnalysisHref(match: Pick<Fixture,"league_id"|"date"|"start_time"|"home_team"|"away_team"|"analysisId">): string | null {
 const day=match.date??(match.start_time?istanbulDay(match.start_time):"");
 if(!validDay(day)||(!archiveLeagues.some(id=>id===match.league_id)&&!isCupLeague(match.league_id)))return null;
 const year=Number(day.slice(0,4));
 const seasonStart=Number(day.slice(5,7))>=7?year:year-1;
 const season=seasonStart+"-"+(seasonStart+1);
 if(!archiveSeasons.some(id=>id===season) || (match.league_id==="tr.1" && season>="2026-2027"))return null;
 if(isCupLeague(match.league_id)&&(season!=="2026-2027"||!/^fixture:openligadb:\d+$/.test(match.analysisId??"")))return null;
 return dailyAnalysisHref({league:match.league_id,season,day,home:match.home_team,away:match.away_team,matchId:match.analysisId});
}


export type SourceBulletinMode = "live" | "scheduled" | "finished";
export function SourceBulletin({variant="full",statusMode,picker=false}:{picker?:boolean;variant?:"full"|"home";statusMode?:SourceBulletinMode}) {
 const [data,setData]=useState<Bulletin|null>(null);
 const [r2,setR2]=useState<R2Bulletin|null>(null);
 const [r2Error,setR2Error]=useState("");
 const [error,setError]=useState("");
 const [version,setVersion]=useState(0);
 const [league,setLeague]=useState("all");
 const [statusFilter,setStatusFilter]=useState("upcoming");
 const status=statusMode??statusFilter;
 const [selectedDay,setDay]=useState<string>();
 const [query,setQuery]=useState("");
 const [today,setToday]=useState("");
 const [now,setNow]=useState(0);
 const day=selectedDay??(league==="all"?today:"");
 const [view,setView]=useState<"cards"|"table">("cards");
 const activeLeague=league;
 useEffect(()=>{
  const update=()=>{const current=new Date();setToday(istanbulDay(current));setNow(current.getTime());};
  update();const interval=setInterval(update,60000);return()=>clearInterval(interval);
 },[]);
 useEffect(()=>{
  const controller=new AbortController();
  const timeout=AbortSignal.timeout(15000);
  setError("");
  fetch("/api/v1/source-bulletin",{signal:AbortSignal.any([controller.signal,timeout]),cache:"no-store"})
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
   .catch(reason=>{if(!controller.signal.aborted)setError(timeout.aborted?"Kaynak isteği zaman aşımına uğradı":reason instanceof Error?reason.message:"Kaynak hatası");});
  return()=>controller.abort();
 },[version]);

 // Source-only OpenLigaDB provides exact kickoff times for Bundesliga and UEFA cups.
 // Other domestic leagues are sourced from the independently verified R2 date-only archive.
 // Read the chosen day once; do not scan a whole season or invent kickoff times.
 useEffect(()=>{
  if(!today)return;
  const controller=new AbortController();
  const timeout=AbortSignal.timeout(15000);
  const requestedDay=day||today;
  const daily=Boolean(day) || status==="finished" || status==="live";
  const near=(Date.parse(requestedDay)-Date.parse(today))/86400000;
  const combined=daily && near>=-3 && near<=7;
  const domestic=["de.bl1","en.pl","es.1","it.1","fr.1","be.1","tr.1"];
  const selectedLeague=domestic.includes(league)?league:"all";
  const days=selectedLeague==="all"?7:14;
  // Current date on the calendar is not an R2 scan range by itself.
  // A blank date means browse upcoming source-backed fixtures.
  const params=new URLSearchParams(daily?{day:requestedDay}:{day:requestedDay,league:selectedLeague,days:String(days)});
  setR2(null);setR2Error("");
  const endpoint=combined?"/api/v1/fixtures/daily":daily?"/api/v1/archive/r2/daily-fixtures":"/api/v1/archive/r2/upcoming-fixtures";
  fetch(endpoint+"?"+params,
   {signal:AbortSignal.any([controller.signal,timeout]),cache:"no-store"})
   .then(async response=>{
    if(!response.ok)throw new Error("R2 günlük fikstürü okunamadı");
    return response.json() as Promise<R2Bulletin>;
   })
   .then(value=>{
    if(!Array.isArray(value.matches)||!Array.isArray(value.failures)||!Array.isArray(value.blocked_leagues)
      ||value.day!==requestedDay||value.matches.length>200||value.matches.some(match=>
       typeof match.id!=="string"||typeof match.league_id!=="string"||
       typeof match.date!=="string"||(daily?match.date!==requestedDay:match.date<requestedDay)||
       typeof match.home_team!=="string"||typeof match.away_team!=="string"||
       (match.kickoff_time!==null && (!combined || !Number.isFinite(Date.parse(match.kickoff_time))))))throw new Error("Günlük fikstür yanıtı geçersiz");
    if(!controller.signal.aborted)setR2({...value,combined});
   })
   .catch(reason=>{if(!controller.signal.aborted)setR2Error(timeout.aborted?"Günlük fikstür isteği zaman aşımına uğradı":reason instanceof Error?reason.message:"R2 hatası");});
  return()=>controller.abort();
 },[today,day,league,status,version]);
 const allMatches=useMemo(()=>{
  const matches=(data?.matches??[])
   .filter(match=>!r2?.combined || match.league_id!=="de.bl1" || matchDate(match)!==r2.day)
   .map(match=>(match.league_id==="de.bl1" || isCupLeague(match.league_id)) && /^\d+$/.test(match.provider_match_id)
    ? {...match,analysisId:"fixture:openligadb:"+match.provider_match_id}:match);
  // Prefer OpenLigaDB Bundesliga rows when that source returned a match.
  // R2 entries are date-only and must not be represented as live scores.
  const observedBundesliga=matches.filter(match=>match.league_id==="de.bl1");
  for(const match of r2?.matches??[]){
   if(!LEAGUES.some(league=>league.id===match.league_id))continue;
   if(!r2?.combined && match.league_id==="de.bl1" && observedBundesliga.filter(row=>
     bundesligaPair(row)===bundesligaPair(match) &&
     Math.abs(Date.parse(matchDate(row))-Date.parse(match.date))<=3*86400000).length===1)continue;
   matches.push({id:"r2:"+match.id,provider_match_id:match.id,league_id:match.league_id,
    league_name:match.league_name,home_team:match.home_team,away_team:match.away_team,
    start_time:match.kickoff_time,date:match.date,status:match.status==="SOURCE_SCORE_REPORTED"?"FINISHED":match.status,
    score:match.score,source:match.source??"R2_SOURCE_REPORTED",analysisId:r2?.combined?"fixture:"+match.id:match.id,
    sqlId:match.sql_match_id,scheduleConflict:match.schedule_conflict});
  }
  return matches;
 },[data,r2]);
 const summary=useMemo(()=>{
  const all=allMatches;
  return {
   live:all.filter(row=>isLive(row.status)&&matchDate(row)===today).length,
   todayUpcoming:all.filter(row=>scheduled(row,today,now)&&matchDate(row)===today).length,
   future:all.filter(row=>scheduled(row,today,now)&&matchDate(row)>today).length,
  };
 },[allMatches,today,now]);
 const shown=useMemo(()=>{
  const needle=query.trim().toLocaleLowerCase("tr-TR");
  const rows=allMatches.filter(match=>{
   const matchDay=matchDate(match);
   if(activeLeague!=="all"&&match.league_id!==activeLeague)return false;
   if(day&&matchDay!==day)return false;
   if(needle&&!(match.home_team+" "+match.away_team).toLocaleLowerCase("tr-TR").includes(needle))return false;
   if(status==="live")return !fixtureOnly(match)&&isLive(match.status);
   if(status==="scheduled")return scheduled(match,today,now);
   if(status==="finished")return isFinished(match.status);
   if(status==="upcoming")return matchDay>=today && !match.scheduleConflict && (
    isLive(match.status) || scheduled(match,today,now) || (matchDay===today && match.status==="FIXTURE_ONLY" && !match.score));
   return true;
  });
  rows.sort((a,b)=>{
   if(status==="upcoming"||status==="live") {
    const live=Number(isLive(b.status))-Number(isLive(a.status));
    if(live)return live;
   }
   return matchDate(a).localeCompare(matchDate(b)) || (a.start_time??"").localeCompare(b.start_time??"");
  });
  return rows.slice(0,LIMIT);
 },[allMatches,day,activeLeague,query,status,today,now]);
 const [localArchive,setLocalArchive] = useState(false);
 useEffect(()=>{
   if (!["localhost","127.0.0.1"].includes(location.hostname)) return;
   const controller = new AbortController();
   fetch("/api/v1/local-archive/status",{signal:controller.signal})
     .then(response=>response.ok ? response.json() : null)
     .then(value=>{if (!controller.signal.aborted && value?.manifest) setLocalArchive(true);})
     .catch(()=>{});
   return ()=>controller.abort();
 },[]);
 const analysisLink = (match:Fixture) => {
   if (localArchive && !match.scheduleConflict && /^fixture:[a-f0-9-]{36}$/i.test(match.analysisId??"")) {
     return "/mac-analisti?archive="+encodeURIComponent(match.analysisId!.slice(8))+"&day="+matchDate(match);
   }
   return bulletinAnalysisHref(match);
 };
 const failedLeagues=[...(data?.failures??[]),...(r2?.failures??[])].map(row=>LEAGUES.find(item=>item.id===row.league_id)?.short??row.league_id).join(", ");
 const sourceFailures=(data?.failures.length??0)+(r2?.failures.length??0)>0;
 const clear=()=>{setLeague("all");setStatusFilter("upcoming");setDay("");setQuery("");};
 return <>
  {variant!=="home" && (!statusMode || statusMode==="scheduled") && <R2DailyBulletin />}
  {picker && <MatchPicker options={shown.flatMap(match => {
    const href = analysisLink(match);
    if (!href || match.scheduleConflict) return [];
    const label = `${matchDate(match)} · ${match.home_team} – ${match.away_team}`;
    return [{href: href.replace(/^\/analysis\?/, "/mac-analisti?"), label}];
  })}/>}
  <section className="card match-list-panel fixture-bulletin" aria-label="Günlük ve yaklaşan futbol maçları">
  <header className="fixture-bulletin-header">
   <div className="fixture-bulletin-title"><span className="fixture-bulletin-eyebrow"><Trophy size={14} aria-hidden="true"/> MAÇ ANALİSTİ / MAÇ BÜLTENİ</span>
    <h2>{variant==="home"?"Bugün ve yaklaşan maçlar":statusMode==="live"?"Canlı karşılaşmalar":statusMode==="finished"?"Tamamlanan karşılaşmalar":statusMode==="scheduled"?"Yaklaşan karşılaşmalar":"Canlı ve yaklaşan maçlar"}</h2>
    <p>OpenLigaDB saatli bülten + R2 doğrulanmış tarihli lig fikstürü · Türkiye saati</p>
   </div>
   <button className="fixture-bulletin-refresh" type="button" onClick={()=>setVersion(n=>n+1)}><RefreshCw size={16} aria-hidden="true"/> Yenile</button>
  </header>
  <div className="fixture-bulletin-stats" role="group" aria-label="Kaynak bülteni özeti">
   <div><span className="fixture-stat-dot fixture-dot-live"/><small>Bugün canlı</small><strong>{data||r2?summary.live:"—"}</strong></div>
   <div><span className="fixture-stat-dot fixture-dot-today"/><small>Bugün planlanan</small><strong>{data||r2?summary.todayUpcoming:"—"}</strong></div>
   <div><span className="fixture-stat-dot fixture-dot-future"/><small>İleri tarihli</small><strong>{data||r2?summary.future:"—"}</strong></div>
  </div>
  <div className="fixture-bulletin-filters">
   <div className="fixture-filter-heading"><strong>Lig / kupa</strong><span>Renkli lig kartlarından seçim yap</span></div>
   <div className="fixture-league-choices" role="group" aria-label="Kaynak lig filtresi">
    {LEAGUES.map(item=><button type="button" key={item.id} onClick={()=>setLeague(item.id)} aria-pressed={activeLeague===item.id}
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
  {error&&r2Error&&!data&&!r2?<div className="fixture-bulletin-empty" role="alert"><strong>Veri kaynağına bağlanılamadı</strong>
   <p>{error}. {r2Error}.</p><button className="quiet-button" onClick={()=>setVersion(n=>n+1)}>Yeniden dene</button></div>:
   !data&&!r2?<div className="fixture-bulletin-empty" role="status"><Clock3 size={23} aria-hidden="true"/><strong>Güncel fikstür okunuyor…</strong></div>:
   <div className="fixture-bulletin-results">
    <div className="fixture-results-heading"><div><strong>{shown.length} karşılaşma</strong><span>{status==="upcoming"?"Geçmiş maçlar bu görünümde gizli. ":""}Sonuç ve saatler yalnız kaynak yanıtından.</span></div>
     <div className="fixture-view-switch" role="group" aria-label="Maç gösterimi">
      <button type="button" aria-label="Kart görünümü" aria-pressed={view==="cards"} className={view==="cards"?"is-selected":""} onClick={()=>setView("cards")}><Grid2X2 size={16} aria-hidden="true"/> Kartlar</button>
      <button type="button" aria-label="Liste görünümü" aria-pressed={view==="table"} className={view==="table"?"is-selected":""} onClick={()=>setView("table")}><List size={16} aria-hidden="true"/> Liste</button>
     </div>
    </div>
    {r2?.sql_coverage && <p className="fixture-bulletin-source-note">
      R2 günlük bölüm {r2.partition_matches ?? "—"} · {r2.sql_coverage.status==="AVAILABLE"
        ? `PostgreSQL aktif kayıt ${r2.sql_coverage.active_matches} · Kimliği eşleşen ${r2.sql_coverage.linked_matches} · Yalnız SQL ${r2.sql_coverage.unmatched_matches}`
        : "PostgreSQL kapsamı doğrulanamadı"}. R2 arşivi lig fikstürlerini, PostgreSQL operasyonel kayıtları kapsar.
    </p>}
    {error&&<p className="fixture-bulletin-warning" role="alert">{error}.</p>}
    {sourceFailures&&<p className="fixture-bulletin-warning" role="alert">Bazı kaynaklar okunamadı: {failedLeagues}. Bu liglerde sıfır maç olduğu anlamına gelmez.</p>}
    {r2Error&&<p className="fixture-bulletin-warning" role="alert">{r2Error}. Diğer liglerin maçları eksik olabilir.</p>}
    {(r2?.blocked_leagues??[]).some(item=>item.league_id==="tr.1")&&(league==="tr.1"||league==="all")&&<p className="fixture-bulletin-warning">Süper Lig 2026–27 için kaynak/lisans engeli devam ediyor; <Link href="/archive?league=tr.1&season=2025-2026">önceki sezon arşivini</Link> inceleyebilirsiniz.</p>}
    <p className="fixture-bulletin-source-note">{day?"Seçilen günün kaynak fikstürleri görüntüleniyor.":"Önümüzdeki "+(activeLeague==="all"?7:14)+" günün R2 lig fikstürleri aranıyor."} Kesin başlama saati veya canlı skor garantisi yoktur.</p>
    {shown.length===0?<div className="fixture-bulletin-empty"><CalendarDays size={24} aria-hidden="true"/><strong>Seçilen filtrelerde maç bulunamadı</strong>
     <p>{statusMode==="live"?"Mevcut kaynak penceresinde canlı durum bildirilen maç yok. Bu, bugün hiç maç olmadığı anlamına gelmez.":statusMode==="finished"?"Kaynağın mevcut penceresinde tamamlanan maç yok. Doğrulanmış sonuçlar için aşağıdaki SQL/R2 bölümünü veya arşivi incele.":<>Filtreleri değiştir veya <Link href="/europe">Avrupa kupaları takviminden</Link> başka bir tarih seç.</>}</p></div>:
     view==="cards"?<div className="fixture-card-grid" aria-label="Maç kartları">
      {shown.map(match=>{
       const tone=leagueTone(match.league_id);
       const finished=isFinished(match.status);
       const live=isLive(match.status);
       const kickoff=match.start_time&&Number.isFinite(Date.parse(match.start_time))?formatMatchTime(match.start_time):match.date+" · Kesin saat yok";
       const href=analysisLink(match);
       return <article className={"fixture-match-card fixture-tone-"+tone+" relative"} key={match.id}>
        {href&&<Link href={href} className="absolute inset-0 z-10 rounded-xl focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-emerald-400" aria-label={match.home_team+" – "+match.away_team+" maç analizini aç"} title="Maç analizini aç"/>}
        <div className="fixture-card-top">
         <span className="fixture-league-tag"><span className="fixture-league-dot" aria-hidden="true"/>{match.league_name}</span>
         <span className={"fixture-match-status"+(live?" is-live":finished?" is-finished":"")}>{live?<span className="fixture-status-pulse" aria-hidden="true"/>:null}{match.scheduleConflict?"Program doğrulanamadı":match.status==="FIXTURE_ONLY"?"Tarihli fikstür":statusLabel(match.status)}</span>
        </div>
        <div className="fixture-card-date"><Clock3 size={14} aria-hidden="true"/>{kickoff}</div>
        <div className="fixture-match-body">
         <div className="fixture-team-names"><strong>{match.home_team}</strong><span>VS</span><strong>{match.away_team}</strong></div>
         <div className="fixture-score" aria-label={finished||live?"Kaynak skoru":"Maç skoru henüz yok"}>{scoreText(match.score)}</div>
        </div>
        <div className="fixture-card-footer"><span><ShieldCheck size={13} aria-hidden="true"/>{match.source==="R2_SOURCE_REPORTED"?"R2 kaynak arşivi":match.source}</span>{match.sqlId&&<Link className="relative z-20 text-link" href={`/matches/${match.sqlId}`}>SQL maç kaydı</Link>}<span>{href?"Analiz · Örneklem ayrıntıda":finished?"Kaynak sonucu":fixtureOnly(match)?"Saat doğrulanmadı":"Oran verisi yok"}</span></div>
       </article>;
      })}
     </div>:
     <div className="records-scroll source-fixtures-scroll" tabIndex={0} role="region" aria-label="Kaynak futbol maçları">
      <table className="records-table source-fixtures-table"><thead><tr><th>Tarih · TSİ</th><th>Turnuva</th><th>Karşılaşma</th><th>Durum</th><th>Skor</th></tr></thead>
       <tbody>{shown.map(match=><tr key={match.id}>
        <td data-label="Tarih · TSİ">{match.start_time?formatMatchTime(match.start_time):match.date+" · Saat yok"}</td><td data-label="Turnuva">{match.league_name}</td>
        <td data-label="Karşılaşma">{analysisLink(match)?<Link href={analysisLink(match)!} className="font-semibold underline underline-offset-2">{match.home_team} – {match.away_team} · Analiz Et</Link>:<>{match.home_team} – {match.away_team}</>}</td>
        <td data-label="Durum">{match.status==="FIXTURE_ONLY"?"Tarihli fikstür":statusLabel(match.status)}</td><td data-label="Skor">{scoreText(match.score)}</td>
       </tr>)}</tbody>
      </table>
     </div>}
   </div>}
  <footer className="fixture-bulletin-footer">
   <span>Son OpenLigaDB gözlemi: {data?formatMatchTime(data.last_observed_at):"—"} · Görüntülenen kaynak: {allMatches.length} kayıt.</span>
   <span>15 dakika önbellek · OpenLigaDB ve doğrulanmış R2 kaynakları ayrı · canlı yayın/başlama saati/odds garantisi yok.</span>
  </footer>
 </section></>;
}
