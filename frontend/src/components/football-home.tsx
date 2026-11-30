"use client";

import Link from "next/link";
import { useEffect, useMemo, useState } from "react";
import { ArrowUpRight, BrainCircuit, CalendarDays, ChartNoAxesCombined, Layers3, RefreshCw, ShieldCheck, Sparkles } from "lucide-react";
import { useApiList } from "@/lib/use-api-list";
import { type Match, formatMatchTime, istanbulDay, summarizeTodaysMatches } from "@/lib/matches";
import { type PredictionSummary } from "@/lib/football-summary";
import { SourceBulletin } from "./source-bulletin";
import { archiveHref } from "@/lib/archive-scope";

type Prediction = PredictionSummary & {
 market?: string | null;
 selection?: string | null;
 model_version?: string | null;
 probability?: number | null;
 confidence?: number | null;
 published_at?: string | null;
};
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
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const text = (value: unknown) => typeof value === "string" && value.trim() ? value : "—";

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
 const predictions = useApiList<Prediction>("predictions?limit=500");
 const [today,setToday] = useState("");
 const [tab,setTab] = useState<HomeTab>("predictions");
 useEffect(()=>{
  const update=()=>setToday(istanbulDay(new Date()));
  update(); const timer=setInterval(update,60000);
  return ()=>clearInterval(timer);
 },[]);
 const todayMatches=matches.rows && today ? summarizeTodaysMatches(matches.rows,today) : null;
 const todaysPredictions=predictions.rows && today ? predictions.rows.filter(p=>p && p.created_at && istanbulDay(p.created_at)===today) : null;
 const recentPredictions=useMemo(()=>[...(predictions.rows??[])].filter(p=>p && typeof p.match_id==="string").sort((a,b)=>String(b.created_at).localeCompare(String(a.created_at))).slice(0,4),[predictions.rows]);
 const matchLookup=useMemo(()=>new Map((matches.rows??[]).filter(m=>m && typeof m.id==="string").map(m=>[m.id,m])),[matches.rows]);
 const dateLabel=today ? new Date(today+"T12:00:00+03:00").toLocaleDateString("tr-TR",{day:"numeric",month:"short",year:"numeric"}) : "Türkiye saati";
 const refresh=()=>{matches.refresh();predictions.refresh();};
 const tabs: {id:HomeTab;label:string}[]=[
  {id:"predictions",label:"Öne Çıkan AI Tahminleri"},
  {id:"fixtures",label:"Yaklaşan Bülten"},
  {id:"results",label:"Sonuçlananlar"},
 ];
 return <div className="premium-dashboard stitch-home" data-testid="stitch-home">
  <section className="navy-overview-hero" aria-label="Futbol veri platformuna giriş">
   <div className="navy-overview-hero-copy">
    <span className="navy-eyebrow">MA-ANALİZ / FUTBOL VERİ PLATFORMU</span>
    <h1>Futbol verisinin<br/><span>daha net hâli.</span></h1>
    <p>Güncel bülten, doğrulanmış maç arşivleri ve kanıta dayalı analizler. Oran veya tahmin kanıtı olmayan alanlar açıkça belirtilir.</p>
    <div className="navy-hero-actions"><Link className="navy-primary-action" href="/matches">Maç Merkezi <ArrowUpRight size={17}/></Link><Link className="navy-secondary-action" href="/analysis">İstatistik &amp; Analiz</Link></div>
   </div>
   <div className="navy-overview-hero-graphic" aria-hidden="true"><div className="navy-signal"><span/><span/><span/><span/><span/></div><span className="navy-graphic-label">SQL • R2 • API</span><div className="navy-hero-orbit"/></div>
  </section>
  <header className="stitch-home-header">
   <div><h1>Genel Bakış</h1><p>Bugünkü maç bülteni, öne çıkan AI tahmin önerileri ve model performansı.</p></div>
   <div className="stitch-home-header-actions">
    <span className="stitch-home-date"><CalendarDays size={15} aria-hidden="true"/> TSİ · {dateLabel}</span>
    <Link className="stitch-home-action" href="/analysis"><Sparkles size={17} aria-hidden="true"/> Analizleri İncele</Link>
    <button className="stitch-home-refresh" type="button" onClick={refresh} aria-label="Genel bakış verilerini yenile"><RefreshCw size={17}/></button>
   </div>
  </header>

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

  <section className="stitch-home-kpis" aria-label="Özet metrikler">
   <SummaryTile label="BUGÜNKÜ MAÇLAR" value={matches.error?"—":todayMatches?.total??"—"} note={matches.error?"Veri okunamadı":todayMatches?"SQL'de kayıtlı maçlar":"Veri okunuyor"} Icon={CalendarDays}/>
   <SummaryTile label="AI TAHMİNİ HAZIR" value={predictions.error?"—":todaysPredictions?.length??"—"} note={predictions.error?"Veri okunamadı":"Bugün kaydedilen; yayın kanıtı yok"} Icon={BrainCircuit} tone="mint"/>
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
      onKeyDown={e=>{if(e.key==="ArrowLeft"||e.key==="ArrowRight"){e.preventDefault();const index=tabs.findIndex(item=>item.id===tab);const direction=e.key==="ArrowRight"?1:-1;const next=tabs[(index+direction+tabs.length)%tabs.length].id;setTab(next);requestAnimationFrame(()=>document.getElementById("stitch-home-tab-"+next)?.focus());}}}>{t.label}{t.id==="predictions"&&predictions.rows!==null ? " ("+recentPredictions.length+")" : ""}</button>)}
    </div>
    <Link href="/matches" className="stitch-home-all-link">Tüm maçlar ve filtreler <ArrowUpRight size={16} aria-hidden="true"/></Link>
   </div>
   <div id="stitch-home-panel-predictions" role="tabpanel" aria-labelledby="stitch-home-tab-predictions" hidden={tab!=="predictions"}>
    <div className="stitch-home-predictions">
     {predictions.error||matches.error ? <div className="stitch-home-blank" role="alert"><strong>Tahmin kayıtları okunamadı</strong><p>Mevcut veriyi göstermiyoruz; kayıt veya oran üretilmedi.</p><button type="button" className="quiet-button" onClick={refresh}>Tekrar dene</button></div>
      : predictions.rows===null||matches.rows===null ? <div className="stitch-home-blank" role="status">Kayıtlı tahminler yükleniyor…</div>
      : recentPredictions.length===0 ? <div className="stitch-home-blank"><BrainCircuit size={26} aria-hidden="true"/><strong>Henüz kayıtlı AI tahmini yok</strong><p>Referans tasarımın kart düzeni hazır. Model seçimi kaydedildiğinde gerçek maç ve kayıt bilgileri burada görünecek; örnek oran veya başarı yüzdesi kullanılmıyor.</p><Link className="stitch-home-blank-link" href="/predictions">Tahmin kayıtlarını aç</Link></div>
      : recentPredictions.map(p=>{
       const match=matchLookup.get(p.match_id);
       const hasId=UUID.test(p.match_id);
       const name=match?match.home_team+" — "+match.away_team:"Maç eşleşmesi bekleniyor";
       const possible=typeof p.probability==="number"&&Number.isFinite(p.probability)&&p.probability>=0&&p.probability<=1?p.probability:null;
       return <article className="stitch-home-prediction-card" key={p.id}>
        <div className="stitch-home-card-head">
         <div><div className="stitch-home-card-meta"><span>{match?.league_name||"Lig belirtilmedi"}</span><span>{match?formatMatchTime(match.start_time):"—"}</span></div><h3>{name}</h3></div>
         <span className="stitch-home-evidence">DOĞRULANMAMIŞ</span>
        </div>
        <div className="stitch-home-pick">
         <div><small>MODEL SEÇİMİ</small><strong>{text(p.selection)}</strong><span>{text(p.market)}</span></div>
         <div className="stitch-home-odds"><small>DOĞRULANMIŞ ORAN</small><strong>—</strong></div>
        </div>
        {possible!==null && <div className="stitch-home-probability"><div><span>Kaydedilmiş model olasılığı</span><strong>{"%"+(possible*100).toFixed(1)}</strong></div><div className="stitch-home-probability-track"><span style={{width:(possible*100)+"%"}}/></div><small>Olasılık tahmindir; doğrulanmış isabet oranı değildir.</small></div>}
        <footer className="stitch-home-card-footer"><small>Kaydedildi: {formatMatchTime(p.created_at)} · {text(p.model_version)}</small>{match&&hasId?<Link href={"/matches/"+encodeURIComponent(p.match_id)}>Analizi Aç <ArrowUpRight size={14}/></Link>:<span>Maç detayı bulunamadı</span>}</footer>
       </article>;
      })}
    </div>
    <p className="stitch-home-evidence-note"><ShieldCheck size={16} aria-hidden="true"/> Geçici model kayıtları gösterilir. Yayınlandığı, oranı ve sonuç isabeti kanıtlanmayan veriler doğrulanmış performans sayılmaz.</p>
   </div>
   <div id="stitch-home-panel-fixtures" role="tabpanel" aria-labelledby="stitch-home-tab-fixtures" hidden={tab!=="fixtures"}>
    {tab==="fixtures" && <SourceBulletin variant="home"/>}
   </div>
   <div id="stitch-home-panel-results" role="tabpanel" aria-labelledby="stitch-home-tab-results" hidden={tab!=="results"}>
    <div className="stitch-home-blank stitch-home-blank-results"><div><h3>Sonuçlandırılmış tahminler</h3><p>Kalıcı yayın ve sonuç doğrulama defteri henüz bulunmuyor. Doğrulanmış kayıtlar oluştuğunda burada listelenecek.</p></div><Link className="stitch-home-blank-link" href="/analysis">Geçmiş Performansı Aç</Link></div>
   </div>
  </section>

  <section className="stitch-home-summary" aria-label="Model performans özeti">
   <div><span>Son 7 Gün Doğruluk</span><strong>—</strong></div>
   <div><span>En Başarılı Lig</span><strong>—</strong></div>
   <div><span>Ortalama Önerilen Oran</span><strong>—</strong></div>
  </section>
  <footer className="stitch-home-footer"><span>Maç bülteni OpenLigaDB kaynak verilerinden; tahminler kaydedilmiş API verilerinden okunur. Eksik istatistik ve oranlar oluşturulmaz.</span><span>MA-ANALİZ · Beta</span></footer>
 </div>;
}
