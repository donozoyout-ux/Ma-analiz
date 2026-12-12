"use client";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { Archive, ArrowUpRight, BarChart3, ChartNoAxesCombined, ShieldCheck } from "lucide-react";

export function AppFooter({v6Enabled = false}: {v6Enabled?: boolean} = {}) {
 const pathname=usePathname();
 if(pathname.startsWith("/stitch-preview")) return null;
 const brand = v6Enabled ? "MAÇ ANALİSTİ" : "MA-ANALİZ";
 return <footer className="navy-site-footer" aria-label={brand+" hakkında ve sayfa bağlantıları"}>
  <div className="navy-footer-inner">
   <section className="navy-footer-about" id="hakkinda" aria-labelledby="navy-footer-about-title">
    <span className="navy-footer-logo"><ChartNoAxesCombined size={20} aria-hidden="true"/> {v6Enabled?"MAÇ ":"MA-"}<strong>{v6Enabled?"ANALİSTİ":"ANALİZ"}</strong></span>
    <h2 id="navy-footer-about-title">Hakkında</h2>
    <p>{brand}, futbol maçlarını, geçmiş kayıtları ve istatistiksel analizleri tek bir yerde incelemek için geliştirilen veri odaklı bir platformdur.</p>
    <p className="navy-footer-description">Amacımız, kaynak ve doğrulama durumlarını açıkça göstererek maç verisini daha anlaşılır hâle getirmek.</p>
   </section>
   <nav className="navy-footer-links" aria-label="Alt menü">
    <h2>Keşfet</h2>
    <Link href="/matches">Maç Merkezi <ArrowUpRight size={14} aria-hidden="true"/></Link>
    <Link href="/predictions">{v6Enabled?"Maç Analisti":"AI Tahminleri"} <ArrowUpRight size={14} aria-hidden="true"/></Link>
    <Link href="/analysis">{v6Enabled?"Model ve Öğrenme":"İstatistik & Analiz"} <BarChart3 size={14} aria-hidden="true"/></Link>
    <Link href="/archive">Veri Arşivi <Archive size={14} aria-hidden="true"/></Link>
   </nav>
   <section className="navy-footer-transparency" aria-labelledby="navy-footer-transparency-title">
    <h2 id="navy-footer-transparency-title"><ShieldCheck size={17} aria-hidden="true"/> Veri şeffaflığı</h2>
    <p>Maç sonuçları, oranlar ve tahminler yalnız mevcut kaynakların sunduğu kapsamda görüntülenir. Eksik bilgiler tahmin edilmez ve doğrulanmamış başarı oranları üretilmez.</p>
    <p>Kaynak gecikmeleri olabilir; anlık maç skoru, oran veya kesin sonuç garantisi verilmez.</p>
   </section>
  </div>
  <div className="navy-footer-bottom">
   <span>© {new Date().getFullYear()} {brand} · Futbol veri ve analiz platformu</span>
   <span>Bilgilendirme amaçlıdır; kesin sonuç ya da kazanç vaadi değildir.</span>
  </div>
 </footer>;
}