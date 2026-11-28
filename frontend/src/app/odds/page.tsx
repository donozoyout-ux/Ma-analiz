import { permanentRedirect } from "next/navigation";
import { legacyDestinations } from "@/lib/navigation";
export default function Page() {
  return <><header className="topbar"><div><div className="eyebrow">MA-ANALİZ / ORAN ANALYSİ</div><h1 className="title">Oran Analizi</h1><p className="page-intro">Oran verileri ve analizi yakında disponibel. Güncel lig/oran takibi için /analysis sayfasına başvurun.</p></div></header><section className="card empty"><div role="alert"><strong>Oran verisi mevcut değil</strong><span>Şu anda canlı odds feed'i entegre edilmedi. Bu ekran örnek görüntüleme içindir; üretim odds backend'i ayrı bir geliştirme aşamasında olacaktır.</span></div></section></>;
}