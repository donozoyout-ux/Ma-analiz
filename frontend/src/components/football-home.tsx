"use client";

import Link from "next/link";
import { useEffect, useMemo, useState } from "react";
import { ArrowUpRight, BrainCircuit, CalendarDays, ChartNoAxesCombined, Layers3, RefreshCw, ShieldCheck, Sparkles } from "lucide-react";
import { useApiList } from "@/lib/use-api-list";
import { type Match, formatMatchTime, istanbulDay, summarizeTodaysMatches } from "@/lib/matches";
import { useReducedMotion } from "@/lib/reduced-motion";
import { type PredictionSummary } from "@/lib/football-summary";
import { SourceBulletin } from "./source-bulletin";
import { TopNavigation } from "./top-navigation";

type Prediction = PredictionSummary & {
  market?: string | null;
  selection?: string | null;
  model_version?: string | null;
  probability?: number | null;
  confidence?: number | null;
  published_at?: string | null;
};
type HomeTab = "predictions" | "fixtures" | "results";
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const text = (value: unknown) => typeof value === "string" && value.trim() ? value : "—";

function SummaryTile({label,value,note,Icon,tone}:{
  label:string;value:string|number;note:string;Icon:typeof CalendarDays;tone?:"mint"|"amber";
}) {
  return (
    <article className="kpi-card">
      <div className="kpi-card-top"><span>{label}</span><Icon size={18} aria-hidden="true"/></div>
      <div className="kpi-card-bottom"><strong className={tone === "mint" ? "is-mint" : tone === "amber" ? "is-amber" : ""}>{value}</strong><small>{note}</small></div>
    </article>
  );
}

export function FootballHome() {
  const matches = useApiList<Match>("matches?limit=500");
  const predictions = useApiList<Prediction>("predictions?limit=500");
  const [today,setToday] = useState("");
  const [tab,setTab] = useState<HomeTab>("predictions");
  const { reduced } = useReducedMotion();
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
  return (
    <div className="premium-dashboard stitch-home" data-testid="stitch-home">
      <TopNavigation />

      <main className="main py-6">
        <section className="hero-section bg-card/50 border-b border-border/30">
          <div className="max-w-7xl mx-auto px-6 py-12">
            <div className="grid lg:grid-cols-2 gap-8 items-center">
              <div>
                <h1 className="hero-title font-display text-4xl md:text-5xl lg:text-6xl font-bold tracking-tight">
                  MA-ANALİZ
                </h1>
                <p className="hero-subtext text-text-secondary md:text-lg leading-relaxed">
                  Gerçek maç verileri, oran hareketleri ve kanıtlandıkça analiz paneli.
                </p>
                <div className="mt-6">
                  <Link href="/analysis" className="btn btn-primary btn-lg">
                    <span className="material-symbols-outlined mr-2">auto_awesome</span>
                    AI Tahminleri İncele
                  </Link>
                  <Link href="/matches" className="btn btn-outline btn-lg ml-4">
                    <span className="material-symbols-outlined mr-2">sports_soccer</span>
                    Maç Merkezi
                  </Link>
                </div>
              </div>
              <div className="hero-stats lg:col-span-2">
                <div className="flex items-center gap-4 text-sm text-text-secondary/70">
                  <span className="material-symbols-outlined text-primary">inventory_2</span>
                  <span>SQL & R2 Arşivleri</span>
                </div>
                <div className="flex items-center gap-4 text-primary font-medium">
                  <span>2</span>
                  <span>Bağlantı</span>
                </div>
              </div>
            </div>
          </div>
        </section>

        <section className="kpi-section bg-panel/60 border-b border-border/30">
          <div className="max-w-7xl mx-auto px-6 py-6">
            <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
              <SummaryTile label="BUGÜNKÜ MAÇLAR" value={matches.error?"—":todayMatches?.total??"—"} note={matches.error?"Veri okunamadı":todayMatches?"SQL'de kayıtlı maçlar":"Veri okunuyor"} Icon={CalendarDays}/>
              <SummaryTile label="AI TAHMİNİ HAZIR" value={predictions.error?"—":todaysPredictions?.length??"—"} note={predictions.error?"Veri okunamadı":"Bugün kaydedilen; yayın kanıtı yok"} Icon={BrainCircuit} tone="mint"/>
              <SummaryTile label="MODEL İSABETİ (30G)" value="—" note="Kalıcı yayın/sonuç kanıtı bekleniyor" Icon={ShieldCheck} tone="mint"/>
              <SummaryTile label="ÖNERİLEN KOMBİNASYON" value="—" note="Doğrulanmış oran ve kupon yok" Icon={Layers3} tone="amber"/>
            </div>
          </div>
        </section>

        <section className="tabs-section bg-card">
          <div className="max-w-7xl mx-auto px-6 pb-4">
            <div className="stitch-home-tabs overflow-x-auto lg:overflow-visible">
              {tabs.map(t=><button key={t.id} type="button" role="tab"
                aria-selected={tab===t.id} aria-controls={"stitch-home-panel-"+t.id}
                tabIndex={tab===t.id?0:-1} className={tab===t.id?"is-active bg-card/50 border-border/30 hover:bg-primary/10 text-text-primary transition-colors duration-200":""}
                onClick={()=>setTab(t.id)}>{t.label}{t.id==="predictions"&&predictions.rows!==null ? " ("+recentPredictions.length+")" : ""}</button>)}
            </div>
          </div>
        </section>

        <section className="summary-section bg-panel">
          <div className="max-w-7xl mx-auto px-6 py-8">
            <div className="grid grid-cols-2 gap-6">
              <div>
                <h3 className="section-title font-semibold text-lg">Model Performans Özeti</h3>
                <div className="grid grid-cols-2 gap-2 mt-3">
                  <span><span>Son 7 Gün Doğruluk</span><strong>—</strong></span>
                  <span><span>En Başarılı Lig</span><strong>—</strong></span>
                  <span><span>Ortalama Önerilen Oran</span><strong>—</strong></span>
                </div>
              </div>
              <div>
                <h3 className="section-title font-semibold text-lg">Hızlı Erişim</h3>
                <ul className="list-disc list-inside text-text-secondary/70 space-y-2">
                  <li><Link href="/matches" className="hover:text-text-primary transition-colors">Maç Merkezi</Link></li>
                  <li><Link href="/predictions" className="hover:text-text-primary transition-colors">AI Tahminleri</Link></li>
                  <li><Link href="/analysis" className="hover:text-text-primary transition-colors">İstatistik & Analiz</Link></li>
                </ul>
              </div>
            </div>
          </div>
        </section>
      </main>
    </div>
  );
}