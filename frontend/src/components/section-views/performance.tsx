import Link from "next/link";
import { ArrowUpRight, BarChart3, ShieldCheck } from "lucide-react";
import { PerformancePanel } from "@/components/performance-panel";
import { BundesligaTeamPerformance } from "@/components/bundesliga-team-performance";
import { StitchPredictionLedger } from "@/components/stitch-prediction-ledger";

export default function Performance({
  strictResponse = false,
  stitchTitle = false,
}: {strictResponse?: boolean; stitchTitle?: boolean} = {}) {
  if (stitchTitle) {
    return <div className="stitch-view-data-analysis">
      <header className="topbar navy-p3-hero navy-p3-hero-analysis">
        <div className="navy-p3-hero-main">
          <span className="navy-p3-eyebrow"><BarChart3 size={16} aria-hidden="true"/> MAÇ ANALİSTİ / VERİSEL ANALİZ</span>
          <h1 className="title">Takım performansı <span>veriyle.</span></h1>
          <p className="page-intro">Lig, sezon ve tam takım adıyla doğrulanmış SQL sonuçlarını analiz et. Form, gol dengesi ve ev/deplasman karşılaştırmaları gerçek maç örneklemine dayanır.</p>
          <span className="navy-p3-hero-note"><ShieldCheck size={16} aria-hidden="true"/> Üç lig · üç sezon · R2 geçmiş arşivi bu hesaplamaya dahil değil</span>
        </div>
        <Link href="/archive" className="navy-p3-hero-link">Arşivi incele <ArrowUpRight size={17} aria-hidden="true"/></Link>
      </header>
      <div className="navy-p3-fact-strip" aria-label="Takım performansı analizinin kapsamı">
       <div><strong>Maç sonuçları</strong><span>Yalnız mevcut PostgreSQL kapsamı</span></div>
       <div><strong>Takım eşleşmesi</strong><span>Kayıttaki tam takım adı</span></div>
       <div><strong>Oran ve model</strong><span>Sonuç analizinden ayrı tutulur</span></div>
      </div>
      <BundesligaTeamPerformance strictResponse enhanced />
      <details className="stitch-analysis-technical">
        <summary>
          <span>Model kayıtları ve tahmin performansı</span>
          <small>Ayrı veri kümesi · yayın kanıtı gerekli</small>
        </summary>
        <div className="stitch-analysis-technical-content">
          <p className="status-strip">Aşağıdaki geçici model kayıtları ve günlük sonuç grafikleri maç performansından farklıdır. Maç öncesi değiştirilemez yayın kanıtı yoksa bağımsız tahmin isabeti olarak yorumlanmamalıdır.</p>
          <StitchPredictionLedger />
          <PerformancePanel legacyOnly />
        </div>
      </details>
    </div>;
  }

  return <>
    <header className="topbar">
      <div>
        <div className="eyebrow">MAÇ ANALİSTİ / SONUÇ TAKİBİ</div>
        <h1 className="title">Tahmin performansı</h1>
        <p className="page-intro">Tahminlerle gerçekleşen sonuçları ayrı değerlendirin. Günlük sonuçları dönem bazında inceleyin.</p>
      </div>
    </header>
    {strictResponse && <StitchPredictionLedger />}
    <BundesligaTeamPerformance strictResponse={strictResponse} />
    {strictResponse && <p className="status-strip">Aşağıdaki günlük grafik geçmiş geçici metriklerdir; maç öncesi yayın kanıtı yoktur ve doğrulanmış yayın performansı değildir.</p>}
    <PerformancePanel legacyOnly={strictResponse} />
  </>;
}
