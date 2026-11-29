import Link from "next/link";
import { Archive, ArrowUpRight, Database, ShieldCheck } from "lucide-react";
import { MatchCenter } from "@/components/match-center";
import { R2BundesligaArchive } from "@/components/r2-bundesliga-archive";

export default function Page() {
 return <div className="navy-p3-archive-content">
  <header className="topbar navy-p3-hero navy-p3-hero-archive">
   <div className="navy-p3-hero-main">
    <span className="navy-p3-eyebrow"><Archive size={16} aria-hidden="true"/> MA-ANALİZ / VERİ ARŞİVİ</span>
    <h1 className="title">Geçmiş maçlar <span>tek arşivde.</span></h1>
    <p className="page-intro">2024–25 sezonundan itibaren erişilebilen maç kayıtlarını lig, sezon ve takıma göre incele. Arşiv sonuçları ile operasyonel kayıtların kapsamları ayrıdır.</p>
    <span className="navy-p3-hero-note"><ShieldCheck size={16} aria-hidden="true"/> R2 dosyaları SHA-256 ile denetlenir · oran kaydı garanti edilmez</span>
   </div>
   <Link href="/matches" className="navy-p3-hero-link">Güncel maçlara git <ArrowUpRight size={17} aria-hidden="true"/></Link>
  </header>
  <div className="navy-p3-fact-strip" aria-label="Arşiv veri kaynakları">
   <div><strong>R2 sezon arşivi</strong><span>Lig · sezon · takım filtresi</span></div>
   <div><strong>Kaynak sonuçları</strong><span>Bağımsız skor teyidi garanti değil</span></div>
   <div><strong>SQL / R2 geçmişi</strong><span>Doğrulanmış kayıt kapsamıyla ayrı arama</span></div>
  </div>
  <section className="navy-p3-r2" aria-labelledby="navy-p3-r2-heading">
   <div className="navy-p3-section-heading"><div><span className="navy-p3-section-kicker"><Archive size={15} aria-hidden="true"/> SEZON ARŞİVİ</span>
    <h2 id="navy-p3-r2-heading">R2 lig ve sezon kayıtları</h2><p>Önce lig ve sezonu seç; aynı arşiv içinde takımı filtrele. Dosyalar salt okunur.</p></div></div>
   <R2BundesligaArchive/>
  </section>
  <section className="navy-p3-historical" aria-labelledby="navy-p3-historical-heading">
   <div className="navy-p3-section-heading"><div><span className="navy-p3-section-kicker"><Database size={15} aria-hidden="true"/> AYRINTILI GEÇMİŞ</span>
    <h2 id="navy-p3-historical-heading">Doğrulanmış maç kayıtlarını ara</h2><p>Bu ayrı arama; tarih, lig, takım ve durumla doğrulanmış tarihsel kayıtları listeler. Sezon arşivi filtresi bu aramayı değiştirmez.</p></div></div>
   <MatchCenter initialSource="history" lockHistory/>
  </section>
 </div>;
}
