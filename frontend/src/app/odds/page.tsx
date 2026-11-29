export default function Page() {
  return <>
    <header className="topbar">
      <div>
        <div className="eyebrow">MA-ANALİZ / ORAN ANALİZİ</div>
        <h1 className="title">Oran Analizi</h1>
        <p className="page-intro">Açılış ve güncel oranlar, piyasa hareketleri ve geçmiş karşılaştırmalar için ayrılmış bağımsız analiz alanı.</p>
      </div>
    </header>
    <section className="card empty" aria-label="Oran veri kaynağı durumu">
      <strong>Oran verisi bağlı değil</strong>
      <span>Doğrulanmış ve kullanımı izinli bir oran sağlayıcısı henüz yapılandırılmadı. Bu nedenle açılış, güncel oran veya oran hareketi hesaplanmıyor.</span>
    </section>
    <p className="scope-note">Verisel Analiz sayfası maç ve takım performansı içindir; bu bölüm yalnız oran verisi ve piyasa analizi için ayrılmıştır.</p>
  </>;
}
