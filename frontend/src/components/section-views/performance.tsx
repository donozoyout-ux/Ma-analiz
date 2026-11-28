import { PerformancePanel } from "@/components/performance-panel";
import { BundesligaTeamPerformance } from "@/components/bundesliga-team-performance";
import { StitchPredictionLedger } from "@/components/stitch-prediction-ledger";

export default function Performance({
  strictResponse = false,
  stitchTitle = false,
}: {strictResponse?: boolean; stitchTitle?: boolean} = {}) {
  if (stitchTitle) {
    return <div className="stitch-view-data-analysis">
      <header className="topbar">
        <div>
          <div className="eyebrow">MA-ANALİZ / VERİSEL ANALİZ</div>
          <h1 className="title">Verisel Analiz</h1>
          <p className="page-intro">Takım formu, gol dengesi ve ev/deplasman performansı. Oran hareketlerinden ayrı, gerçek maç sonuçlarına odaklanır.</p>
        </div>
      </header>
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
        <div className="eyebrow">MA-ANALİZ / SONUÇ TAKİBİ</div>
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
