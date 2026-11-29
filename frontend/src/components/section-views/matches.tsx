import Link from "next/link";
import { ArrowUpRight, ShieldCheck } from "lucide-react";
import { MatchCenter } from "@/components/match-center";

export default function Page() {
 return <>
  <header className="topbar navy-match-hero">
   <div className="navy-match-hero-copy">
    <div className="eyebrow">MA-ANALİZ / MAÇ MERKEZİ</div>
    <h1 className="title">Maç Merkezi <span>tek ekranda.</span></h1>
    <p className="page-intro">Canlı bildirilen maçlar, yaklaşan fikstür ve tamamlanan karşılaşmalar. Lig renklendirmesi, güçlü filtreler ve doğrulanmış geçmiş kayıtları bir arada.</p>
    <span className="navy-match-trust"><ShieldCheck size={15} aria-hidden="true"/> Gerçek kaynak verileri · Türkiye saati · doğrulanmamış oran gösterilmez</span>
   </div>
   <Link href="/archive" className="navy-match-hero-link">Veri Arşivi <ArrowUpRight size={17} aria-hidden="true"/></Link>
  </header>
  <MatchCenter />
 </>;
}
