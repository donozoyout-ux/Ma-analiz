# Bundesliga maç önü R2 kayıt pilotu

## 5 Aralık 2026 salt okunur planı

Durum **PLAN_ONLY**. 12.33 TSİ ölçümü R2 arşivinde **21 okuma** yaptı. Bir maç planlandı, beş uygun fikstür tek maç sınırı nedeniyle dışarıda kaldı.

| Alan | Değer |
|---|---|
| Maç | FC Augsburg – 1. FC Köln |
| Sabit maç kimliği | 64b84876-898a-57a8-babe-b5aa93f66387 |
| Lig / sezon | de.bl1 / 2026-2027 |
| Doğrulanmış başlama | 5 Aralık 2026 17.30 TSİ |
| Kaynak gözlemi | 5 Aralık 2026 12.33.28 TSİ |
| Kaynak / lisans | OpenLigaDB / ODbL 1.0 |
| Model / kalibrasyon | venue-poisson-v3.1 / MODEL_NOT_CALIBRATED |
| Kullanılabilir geçmiş | 633 lig maçı, 10 iç saha ve 10 deplasman model girdisi |
| Hedef bucket | sdfgdsgdg |
| Input SHA-256 | dd5459142f62f24e3c847cee367ac34a69bae64b5125af9f6102e6496f6663e2 |
| Snapshot SHA-256 | 149955fe44f6a415f6cedc10234a6824281eb40ab6a7eb6964233a10bb33b6af |

Tam nesne anahtarı

    prematch-evidence/v1/season=2026-2027/league=de.bl1/date=2026-12-05/match=fe90d38178d108a60457e450aaf958bf486073cf550d4fbbb67741263e8bd822/model=venue-poisson-v3.1/source=dd5459142f62f24e3c847cee367ac34a69bae64b5125af9f6102e6496f6663e2.json

Plan ve snapshot yerel dosyalara aktarılıp tekrar geri okundu. OpenLigaDB’nin ayrı maç sorgusu saat, takım sırası ve sağlayıcı içerik hash’inin değişmediğini doğruladı. [OpenLigaDB fikstür kaynağı](https://api.openligadb.de/getmatchdata/bl1/2026) · [OpenLigaDB lisansı](https://www.openligadb.de/lizenz)

## Geçici erişim ve yazım sözleşmesi

- Pilot bugün için bir maçla sınırlı. Salt okunur planın bütçesi 296 R2 işlemi, kalan dört işlem kapsam ve geri okuma kontrollerine ayrılır. Uygulama oturumu kendi kalan okuma bütçesini izler. Daha geniş bir pilot ayrı onay gerektirir.
- Geçici erişim isteği hedef bucket ve yalnız tam nesne anahtarını gönderir. Eylem listesi GetObject, HeadObject ve PutObject ile sınırlıdır. Süre en fazla 900 saniye ve maç başlangıcını aşamaz. Önce salt okunur kaynakla kapsam dışındaki referans nesnenin varlığı doğrulanır. Yeni oturumdan o nesneye HEAD ve pilot klasöründe LIST isteklerinin reddedilmesi gerekir. Nasıl kısıtlandığı doğrulanamayan oturum kullanılamaz. Eylem listesi hesap tarafından reddedilirse geniş izin grubuna geçiş yapılmaz. Cloudflare API referansı eylem listesini belgeliyor. S3 rehberinde farklı bir destek notu bulunduğu için gerçek hesap doğrulaması zorunludur. [Cloudflare Temporary Credentials API](https://developers.cloudflare.com/api/resources/r2/subresources/temporary_credentials/methods/create/) · [Cloudflare S3 rehberi](https://developers.cloudflare.com/r2/api/s3/temporary-credentials/)
- Gerçek yazım için kullanıcı tam anahtar ve snapshot SHA-256 değerini ayrıca onaylar. Uygulama ayrı OpenLigaDB GET isteğiyle kimliği, kaynak revizyonunu, maç durumunu ve başlama zamanını yeniden doğrular. Dosyadan geri yüklenen snapshot’ın SHA-256 değeri onayla birebir eşleşmelidir. Planın saat, kaynak revizyonu veya içeriği değişirse yeni onay gerekir.
- Koşullu PUT, mevcut nesnenin üzerine yazılmasını önler. Aynı anahtar ve baytlar doğrulanırsa işlem idempotent olarak raporlanır. Farklı içerik reddedilir. S3 LastModified değeri ve saniye hassasiyetindeki güvenli üst sınır başlama saatinden önce olmalıdır. PUT kabulü sonrası geri okuma kaybolursa sonuç kısmi olarak, PUT yanıtı kaybolursa belirsiz olarak kaydedilir. Silme veya üzerine yazma çağrısı yapılmaz.
- Sonraki gün plan_settlement, aynı anahtarı ve SHA-256 değerini salt okunur yükler. Açılış saati ve kaynak kimliği eşleştikten sonra OpenLigaDB FINAL skoru bağımsız R2 skoruyla karşılaştırılır. Sonuç kanıtı ayrı append-only kayıt olarak bellekte denenir.

## Çalıştırma

Backend dizininden, mevcut DAILY_ANALYSIS_READ_R2_* salt okunur ortam değişkenleriyle:

    python -m app.jobs.bundesliga_prematch_pilot --day 2026-12-05 --output-dir <yeni-yerel-klasör>

Komut plan.json ile onaya bağlanan snapshot.json baytlarını kaydeder. load_plan aynı baytları SHA-256 kontrolüyle belleğe yükler. Bu giriş noktasında kimlik bilgisi üretme veya uygulama komutu bulunmaz.

**Üretim R2 PUT · NO-GO.** Ayrılmış Cloudflare geçici yazma kimlik bilgisi bu çalışmada mevcut değildi. Gerçek hesapta dar izin doğrulaması, ayrı kullanıcı onayı ve canlı LastModified geri okuması tamamlanmadı. PUT, SQL yazımı, migration, silme, cron ve tahmin yayını NOT_RUN. İzole testler yazım ve readback sözleşmesini doğrular.
