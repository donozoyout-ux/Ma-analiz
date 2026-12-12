import Link from "next/link";
import { ArrowUpRight, BrainCircuit, ShieldCheck } from "lucide-react";
import { StitchPredictionLedger } from "@/components/stitch-prediction-ledger";

export default function Predictions() {
 return <div className="stitch-view-predictions">
  <header className="topbar navy-p3-hero navy-p3-hero-predictions">
   <div className="navy-p3-hero-main">
    <span className="navy-p3-eyebrow"><BrainCircuit size={16} aria-hidden="true"/> MAÇ ANALİSTİ / MODEL KAYITLARI</span>
    <h1 className="title">AI Tahminleri <span>şeffaf biçimde.</span></h1>
    <p className="page-intro">Model seçimlerini, kayıt zamanlarını ve kanıt durumlarını tek ekranda incele. Yayımlanmamış tahminler doğrulanmış başarı sayılmaz.</p>
    <span className="navy-p3-hero-note"><ShieldCheck size={16} aria-hidden="true"/> Kamuya yayın kanıtı doğrulanmadı · isabet veya oran iddiası yok</span>
   </div>
   <Link href="/analysis" className="navy-p3-hero-link">Takım analizine git <ArrowUpRight size={17} aria-hidden="true"/></Link>
  </header>
  <div className="navy-p3-fact-strip" aria-label="Tahmin kayıtlarının kapsamı">
   <div><strong>Model kayıtları</strong><span>API tarafından döndürülen seçimler</span></div>
   <div><strong>Kanıt durumu</strong><span>Yayın doğrulaması bekleniyor</span></div>
   <div><strong>Oran kapsamı</strong><span>Doğrulanmış oran sunulmuyor</span></div>
  </div>
  <StitchPredictionLedger compactFilters />
 </div>;
}
