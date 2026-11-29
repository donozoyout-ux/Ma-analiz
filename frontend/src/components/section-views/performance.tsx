import { PerformancePanel } from "@/components/performance-panel";
import { BundesligaTeamPerformance } from "@/components/bundesliga-team-performance";
export default function Performance(){ return <><header className="topbar"><div><div className="eyebrow">macanalizi / SONUÇ TAKİBİ</div><h1 className="title">Tahmin performansı</h1><p className="page-intro">Tahminlerle gerçekleşen sonuçları ayrı değerlendirin. Günlük sonuçları dönem bazında inceleyin.</p></div></header><BundesligaTeamPerformance /><PerformancePanel /></>; }
