import { StitchPredictionLedger } from "@/components/stitch-prediction-ledger";
export default function Predictions() {
 return <div className="stitch-view-predictions">
  <header className="topbar"><div><div className="eyebrow">MA-ANALİZ / AI TAHMİNLERİ</div><h1 className="title">AI Tahminleri</h1><p className="page-intro">Yalnız API'deki kayıtlı model seçimleri. Yayın kanıtı bulunmayan tahminler doğrulanmış başarı değildir.</p></div></header>
  <StitchPredictionLedger compactFilters />
 </div>;
}
