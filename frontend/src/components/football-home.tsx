"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { ArrowUpRight, BrainCircuit, CalendarDays, ChartNoAxesCombined, Layers3, RefreshCw, ShieldCheck, Sparkles } from "lucide-react";
import { useApiList } from "@/lib/use-api-list";
import { type Match, formatMatchTime, istanbulDay, summarizeTodaysMatches } from "@/lib/matches";
import { dailyAnalysisHref } from "@/lib/daily-analysis-link";
import { SourceBulletin } from "./source-bulletin";
import { archiveHref } from "@/lib/archive-scope";

type DailyCard = {
 match_id: string; day: string; league: string; season: string; league_name: string;
 home_team: string; away_team: string; kickoff: string | null; model_version: string;
 source_revision: string; status: string; risk: string; publication_receipt: string | null;
 delivery?: "PREVIEW" | "ARCHIVED"; fixture_resolved?: boolean; fixture_source?: string; fixture_licence?: string; history_source?: string;
 publication_status: "PUBLISHED" | "UNPUBLISHED";
 input_sha256?: string | null;
 coverage: {league: number; home: number; away: number};
 markets: Record<string,{selection:string;probability:number}>;
 ai: { status: string; sections?: Record<string, {evidence_id:string;text:string}[]> };
};
type PendingFixture = { id:string; date:string; league_id:string; league_name:string; season:string;
 home_team:string; away_team:string; kickoff_time:string|null; source:string };
type DailyFeed = { status: string; ai_configured: boolean; published: DailyCard[]; statistical: DailyCard[];
 pending?: PendingFixture[] };

const marketLabels: Record<string,string> = {"1X2":"Maç sonucu", OVER_UNDER_2_5:"2,5 gol", BTTS:"Karşılıklı gol"};
const selectionLabels: Record<string,string> = {OVER:"Üst",UNDER:"Alt",YES:"Var",NO:"Yok"};
const reasons: Record<string,string> = {
 NO_ELIGIBLE_FIXTURES: "Bugün uygun maç yok.",
 AWAITING_ANALYSIS: "Doğrulanmış bülten maçları için analiz hazırlanması bekleniyor.",
 SOURCE_UNAVAILABLE: "Doğrulanmış kaynağa ulaşılamıyor.",
 HISTORY_UNAVAILABLE: "Maç bulundu. Geçmiş maç kanıtı şu anda okunamıyor.",
 KICKOFF_UNVERIFIED: "Doğrulanmış maç önü saat kanıtı bekleniyor.",
 INSUFFICIENT_DATA: "Maç öncesi örneklem yetersiz.",
 MODEL_NOT_CALIBRATED: "Model pazar eşiklerini geçmedi.",
};
const percent = new Intl.NumberFormat("tr-TR",{style:"percent",maximumFractionDigits:1});

function DailyPredictionCard({item,aiConfigured}:{item:DailyCard;aiConfigured:boolean}) {
 const [aiPreview,setAiPreview]=useState<{status:string;sections?:Record<string,{evidence_id:string;text:string}[]>;reason?:string}|null>(null);
 const [aiLoading,setAiLoading]=useState(false);
 const [aiError,setAiError]=useState("");
 const eligibleForAi = Boolean(aiConfigured && item.delivery==="PREVIEW" && item.input_sha256 &&
   /^[a-f0-9]{64}$/.test(item.input_sha256) && item.kickoff &&
   Number.isFinite(Date.parse(item.kickoff)) && Date.parse(item.kickoff)>Date.now());
 const requestAi=async()=>{
  if(!eligibleForAi||aiLoading)return;
  setAiLoading(true);setAiError("");
  try{
   const response=await fetch("/api/v1/predictions/daily/ai-preview",{
    method:"POST",cache:"no-store",headers:{"Content-Type":"application/json"},
    body:JSON.stringify({match_id:item.match_id,input_sha256:item.input_sha256}),
   });
   const value=await response.json();
   if(!response.ok)throw new Error(
    value.detail==="AI_PREVIEW_DISABLED"?"AI yorumlama henüz etkinleştirilmedi.":
    value.detail==="AI_PREVIEW_HOURLY_LIMIT"?"Saatlik AI analiz sınırına ulaşıldı.":
    value.detail==="VERIFIED_PREMATCH_PREVIEW_NOT_AVAILABLE"?"Maç öncesi kanıt süresi doldu veya doğrulanamadı.":
    "AI yorumu kullanılamıyor."
   );
   if(value.match_id!==item.match_id || value.input_sha256!==item.input_sha256 || value.publication_status!=="UNPUBLISHED")
    throw new Error("AI yanıtının maç kimliği doğrulanamadı.");
   setAiPreview(value);
  }catch(error){setAiError(error instanceof Error?error.message:"AI yorumu alınamadı.");}
  finally{setAiLoading(false);}
 };
 const published = item.publication_status === "PUBLISHED" && Boolean(item.publication_receipt);
 const commentary = aiPreview?.status==="AVAILABLE" ? (aiPreview.sections?.summary??[]) : (item.ai.sections?.summary??[]);
 return <article className="stitch-home-prediction-card">
  <div className="stitch-home-card-head">
   <div><div className="stitch-home-card-meta"><span>{item.league_name}</span>
    <span>{item.kickoff ? formatMatchTime(item.kickoff) + " TSİ" : item.day + " · Saat doğrulanmadı"}</span></div>
    <h3>{item.home_team} — {item.away_team}</h3></div>
   <span className="stitch-home-evidence">{published ? "Yayımlanmış tahmin" : item.delivery === "PREVIEW" ? "İstatistiksel analiz · Önizleme" : "İstatistiksel analiz"}</span>
  </div>
  {item.status === "CALIBRATED" && Object.keys(item.markets).length > 0 ? <div className="stitch-home-pick">
   {Object.entries(item.markets).map(([market,entry])=><div key={market}>
    <small>{marketLabels[market]}</small><strong>{selectionLabels[entry.selection] ?? entry.selection}</strong>
    <span>{percent.format(entry.probability)} model olasılığı</span>
   </div>)}
  </div> : <p>{reasons[item.status] ?? "Kalibre edilmiş model seçimi yok."}</p>}
  <p>Risk {item.risk === "LIMITED_DATA" ? "sınırlı örneklem" : "model belirsizliği"} ·
   Lig {item.coverage.league} · İç saha {item.coverage.home} · Deplasman {item.coverage.away} maç</p>
  {item.ai.status === "AVAILABLE" && commentary.length > 0
    ? <p>{commentary.map(claim=>claim.text).join(" ")}</p>
    : <p>{item.ai.status === "NOT_REQUESTED" ? "AI yorumu bekleniyor." : item.ai.status === "AI_INVALID_OUTPUT" ? "AI yorumu kanıt doğrulamasından geçemedi." : "AI değerlendirmesi kullanılamıyor."}</p>}
  <footer className="stitch-home-card-footer">
   <small>Fikstür {item.fixture_source ?? "OpenFootball"} {item.fixture_licence ?? ""} · Geçmiş {item.history_source ?? "R2 / OpenFootball"} {item.source_revision.slice(0,12)} · {item.model_version}</small>
   <Link href={dailyAnalysisHref({league:item.league,season:item.season,day:item.day,
     home:item.home_team,away:item.away_team,matchId:item.delivery === "PREVIEW" || item.fixture_resolved ? "fixture:"+item.match_id : item.match_id})}>Detaylı Analiz <ArrowUpRight size={14}/></Link>
  </footer>
 </article>;
}
type HomeTab = "predictions" | "fixtures" | "results";
const ARCHIVED_LEAGUES = [
 {id:"en.pl",name:"Premier League",country:"İngiltere",accent:"#7041a3"},
 {id:"es.1",name:"La Liga",country:"İspanya",accent:"#c82c46"},
 {id:"de.bl1",name:"Bundesliga",country:"Almanya",accent:"#d71932"},
 {id:"it.1",name:"Serie A",country:"İtalya",accent:"#246bb4"},
 {id:"fr.1",name:"Ligue 1",country:"Fransa",accent:"#143d7a"},
 {id:"be.1",name:"Pro League",country:"Belçika",accent:"#b88422"},
 {id:"tr.1",name:"Süper Lig",country:"Türkiye",accent:"#dd3541"},
] as const;
function SummaryTile({label,value,note,Icon,tone}:{
 label:string;value:string|number;note:string;Icon:typeof CalendarDays;tone?:"mint"|"amber";
}) {
 return <article className="stitch-home-kpi">
  <div className="stitch-home-kpi-top"><span>{label}</span><Icon size={18} aria-hidden="true"/></div>
  <div className="stitch-home-kpi-bottom"><strong className={tone === "mint" ? "is-mint" : tone === "amber" ? "is-amber" : ""}>{value}</strong><small>{note}</small></div>
 </article>;
}

export function FootballHome() {
 const matches = useApiList<Match>("matches?limit=500");
 const [feed,setFeed] = useState<{data?:DailyFeed;error?:boolean}>({});
 const [feedVersion,setFeedVersion] = useState(0);
 useEffect(()=>{
  const controller = new AbortController();
  const timeout = setTimeout(()=>controller.abort("timeout"),15000);
  fetch("/api/v1/predictions/daily",{signal:controller.signal,cache:"no-store"})
   .then(async response=>{
    if(!response.ok) throw new Error();
    const data:DailyFeed = await response.json();
    if(!Array.isArray(data.published)||!Array.isArray(data.statistical)) throw new Error();
    if(!controller.signal.aborted)setFeed({data});
   })
   .catch(()=>{if(controller.signal.reason!=="unmount")setFeed({error:true});})
   .finally(()=>clearTimeout(timeout));
  return ()=>{clearTimeout(timeout);controller.abort("unmount");};
 },[feedVersion]);
 const [today,setToday] = useState("");
 const [tab,setTab] = useState<HomeTab>("predictions");
 useEffect(()=>{
  const update=()=>setToday(istanbulDay(new Date()));
  update(); const timer=setInterval(update,60000);
  return ()=>clearInterval(timer);
 },[]);
 const todayMatches=matches.rows && today ? summarizeTodaysMatches(matches.rows,today) : null;
 const published=feed.data?.published.filter(item=>item.publication_status==="PUBLISHED" && item.publication_receipt)??[];
 const statistical=feed.data?.statistical.filter(item=>item.publication_status==="UNPUBLISHED")??[];
 const dateLabel=today ? new Date(today+"T12:00:00+03:00").toLocaleDateString("tr-TR",{day:"numeric",month:"short",year:"numeric"}) : "Türkiye saati";
 const refresh=()=>{matches.refresh();setFeed({});setFeedVersion(value=>value+1);};
 const tabs: {id:HomeTab;label:string}[]=[
  {id:"predictions",label:"Analiz & AI"},
  {id:"fixtures",label:"Yaklaşan Bülten"},
  {id:"results",label:"Sonuçlananlar"},
 ];
 return <div className="premium-dashboard stitch-home" data-testid="stitch-home">
  <header className="stitch-home-header">
   <div><h1>Genel Bakış</h1><p>Kaynakla desteklenen maç analizleri, isteğe bağlı AI yorumları ve model performansı.</p></div>
   <div className="stitch-home-header-actions">
    <span className="stitch-home-date"><CalendarDays size={15} aria-hidden="true"/> TSİ · {dateLabel}</span>
    <Link className="stitch-home-action" href="/analysis"><Sparkles size={17} aria-hidden="true"/> Analizleri İncele</Link>
    <button className="stitch-home-refresh" type="button" onClick={refresh} aria-label="Genel bakış verilerini yenile"><RefreshCw size={17}/></button>
   </div>
  </header>

  <section className="stitch-home-kpis" aria-label="Özet metrikler">
   <SummaryTile label="BUGÜN SQL MAÇLARI" value={matches.error?"—":todayMatches?.total??"—"} note={matches.error?"Veri okunamadı":todayMatches?"SQL'de kayıtlı maçlar":"Veri okunuyor"} Icon={CalendarDays}/>
   <SummaryTile label="YAYINLANMIŞ TAHMİN" value={feed.data?published.length:"—"} note="Maç öncesi yayın kaydı" Icon={BrainCircuit} tone="mint"/>
   <SummaryTile label="MODEL İSABETİ (30G)" value="—" note="Kalıcı yayın/sonuç kanıtı bekleniyor" Icon={ShieldCheck} tone="mint"/>
   <SummaryTile label="ÖNERİLEN KOMBİNASYON" value="—" note="Doğrulanmış oran ve kupon yok" Icon={Layers3} tone="amber"/>
  </section>

  <section className="stitch-home-feed" aria-label="Maç ve tahmin akışı">
   <div className="stitch-home-feed-header">
    <div className="stitch-home-tabs" role="tablist" aria-label="Genel bakış sekmeleri">
     {tabs.map(t=><button key={t.id} type="button" role="tab" id={"stitch-home-tab-"+t.id}
      aria-selected={tab===t.id} aria-controls={"stitch-home-panel-"+t.id}
      tabIndex={tab===t.id?0:-1} className={tab===t.id?"is-active":""}
      onClick={()=>setTab(t.id)}
      onKeyDown={e=>{if(e.key==="ArrowLeft"||e.key==="ArrowRight"){e.preventDefault();const index=tabs.findIndex(item=>item.id===tab);const direction=e.key==="ArrowRight"?1:-1;const next=tabs[(index+direction+tabs.length)%tabs.length].id;setTab(next);requestAnimationFrame(()=>document.getElementById("stitch-home-tab-"+next)?.focus());}}}>{t.label}{t.id==="predictions"&&feed.data ? " ("+published.length+")" : ""}</button>)}
    </div>
    <Link href="/matches" className="stitch-home-all-link">Tüm maçlar ve filtreler <ArrowUpRight size={16} aria-hidden="true"/></Link>
   </div>
   <div id="stitch-home-panel-predictions" role="tabpanel" aria-labelledby="stitch-home-tab-predictions" hidden={tab!=="predictions"}>
    {feed.error ? <div className="stitch-home-blank" role="alert"><strong>Tahmin kayıtları okunamadı</strong>
      <button type="button" className="quiet-button" onClick={refresh}>Tekrar dene</button></div>
     : !feed.data ? <div className="stitch-home-blank" role="status">Günlük tahmin kayıtları yükleniyor…</div>
     : <>
       {published.length > 0 && <section aria-label="Yayımlanmış tahminler">
        <div className="stitch-home-predictions">{published.map(item=><DailyPredictionCard key={item.match_id} item={item} aiConfigured={Boolean(feed.data?.ai_configured)}/>)}</div>
       </section>}
       {statistical.length > 0 && <section aria-label="İstatistiksel analizler">
        <div className="stitch-home-predictions">{statistical.map(item=><DailyPredictionCard key={item.match_id} item={item} aiConfigured={Boolean(feed.data?.ai_configured)}/>)}</div>
       </section>}
       {feed.data.pending && feed.data.pending.length > 0 && <section aria-label="Analizi hazırlanamayan maçlar" className="stitch-home-blank">
        <strong>Geçmiş maç kanıtı şu anda okunamıyor</strong>
        <ul>{feed.data.pending.map(item=><li key={item.id}>
         <Link href={dailyAnalysisHref({league:item.league_id,season:item.season,day:item.date,
           home:item.home_team,away:item.away_team,matchId:"fixture:"+item.id})}>
          {item.home_team} — {item.away_team} · {item.league_name} · {item.kickoff_time ? formatMatchTime(item.kickoff_time) : item.date} · {item.source}
         </Link>
        </li>)}</ul>
       </section>}
       {!published.length && !statistical.length && !feed.data.pending?.length && <div className="stitch-home-blank">
        <BrainCircuit size={26} aria-hidden="true"/><strong>Henüz yayınlanmış tahmin bulunmuyor</strong>
        <p>{reasons[feed.data.status] ?? "Bugün gösterilebilecek analiz kaydı yok."}</p>
        {!feed.data.ai_configured && <p>AI sağlayıcısı kullanılamıyor.</p>}
        <Link className="stitch-home-blank-link" href="/predictions">Tahmin kayıtlarını aç</Link>
       </div>}
     </>}
   </div>
   <div id="stitch-home-panel-fixtures" role="tabpanel" aria-labelledby="stitch-home-tab-fixtures" hidden={tab!=="fixtures"}>
    {tab==="fixtures" && <SourceBulletin variant="home"/>}
   </div>
   <div id="stitch-home-panel-results" role="tabpanel" aria-labelledby="stitch-home-tab-results" hidden={tab!=="results"}>
    <div className="stitch-home-blank stitch-home-blank-results"><div><h3>Sonuçlandırılmış tahminler</h3><p>Kalıcı yayın ve sonuç doğrulama defteri henüz bulunmuyor. Doğrulanmış kayıtlar oluştuğunda burada listelenecek.</p></div><Link className="stitch-home-blank-link" href="/analysis">Geçmiş Performansı Aç</Link></div>
   </div>
  </section>

  <section aria-labelledby="home-leagues-title" className="mb-7">
   <div className="mb-4 flex flex-wrap items-end justify-between gap-3">
    <div><span className="navy-eyebrow">MA-ANALİZ / LİG ARŞİVLERİ</span><h2 id="home-leagues-title" className="mt-2 text-xl font-bold tracking-tight text-slate-900">Eklenen 7 lig</h2><p className="mt-1 text-sm text-slate-500">2024–25 sezonundan itibaren R2 kaynak fikstürleri. Canlı bülten kapsamından ayrıdır.</p></div>
    <Link href="/archive" className="text-sm font-semibold text-red-700 hover:underline">Veri arşivine git <ArrowUpRight size={15} className="inline" aria-hidden="true"/></Link>
   </div>
   <div className="grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-7">
    {ARCHIVED_LEAGUES.map(league=><Link key={league.id} href={archiveHref(league.id)} aria-label={league.name+" arşivine git"} className="group flex min-h-[115px] flex-col justify-between rounded-2xl border border-slate-200 bg-white p-4 shadow-sm transition-all hover:-translate-y-0.5 hover:shadow-md focus-visible:outline focus-visible:outline-2 focus-visible:outline-red-600 motion-reduce:transform-none motion-reduce:transition-none">
     <span className="mb-3 h-1.5 w-10 rounded-full" style={{backgroundColor:league.accent}} aria-hidden="true"/>
     <div><strong className="block text-sm font-bold text-slate-900">{league.name}</strong><span className="mt-1 block text-xs text-slate-500">{league.country}</span></div>
     <span className="mt-3 text-[11px] font-medium text-red-700">R2 arşivi <ArrowUpRight size={12} className="inline" aria-hidden="true"/></span>
    </Link>)}
   </div>
   <p className="mt-3 text-xs text-slate-500">Süper Lig 2026–27 verisi kaynak/lisans nedeniyle mevcut değil. Arşivdeki skorlar kaynak tarafından bildirilmiştir; tümü bağımsız doğrulanmış sonuç değildir.</p>
  </section>

  <section className="stitch-home-summary" aria-label="Model performans özeti">
   <div><span>Son 7 Gün Doğruluk</span><strong>—</strong></div>
   <div><span>En Başarılı Lig</span><strong>—</strong></div>
   <div><span>Ortalama Önerilen Oran</span><strong>—</strong></div>
  </section>
  <footer className="stitch-home-footer"><span>Yaklaşan bülten OpenLigaDB kaynak verilerini kullanır. Tahminler doğrulanmış R2 analizi ve yayın makbuzlarından okunur.</span><span>MA-ANALİZ · Beta</span></footer>


 </div>;
}
