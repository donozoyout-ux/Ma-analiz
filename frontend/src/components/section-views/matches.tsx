import Link from "next/link";
import { ArrowUpRight, ShieldCheck } from "lucide-react";
import { MatchCenter } from "@/components/match-center";

export default function Page() {
 return <>
  <header className="topbar navy-match-hero">
   <div className="navy-match-hero-copy">
    <div className="eyebrow">MAÇ ANALİSTİ / MAÇ MERKEZİ</div>
    <h1 className="title">Maç Merkezi <span>tek ekranda.</span></h1>
    <p className="page-intro">Kaynağın bildirdiği güncel bülteni lig, tarih ve takıma göre filtrele. Geçmiş sezonların R2 kayıtları Veri Arşivi’nde.</p>
    <span className="navy-match-trust"><ShieldCheck size={15} aria-hidden="true"/> Gerçek kaynak verileri · Türkiye saati · doğrulanmamış oran gösterilmez</span>
   </div>
   <Link href="/archive" className="navy-match-hero-link">Veri Arşivi <ArrowUpRight size={17} aria-hidden="true"/></Link>
   <Link href="/analysis" className="navy-match-hero-link">Maç Analizi <ArrowUpRight size={17} aria-hidden="true"/></Link>
  </header>
  <MatchCenter />
 </>;
}
