# Bundesliga maç önü R2 kayıt pilotu

## 5 Aralık 2026 salt okunur planı

Durum **PLAN_ONLY**. R2 arşivinde **21 okuma** yapıldı. Açıkça seçilen tek maç için bir snapshot belleğe yazıldı ve geri okundu.

| Alan | Değer |
|---|---|
| Maç | Eintracht Frankfurt – SV Werder Bremen |
| OpenLigaDB maç kimliği | 83259 |
| Sabit maç kimliği | 5b31e6a2-90b1-570a-9fc3-69fd57eb49e9 |
| Lig / sezon | de.bl1 / 2026-2027 |
| Doğrulanmış başlama | 5 Aralık 2026 20.30 TSİ |
| Kaynak gözlemi | 5 Aralık 2026 12.56.04 TSİ |
| Bağımsız maç doğrulaması | 5 Aralık 2026 12.57.02 TSİ |
| Kaynak / lisans | OpenLigaDB / ODbL 1.0 |
| Kaynak içerik SHA-256 | `f1c393b62c411958c8b2d18adf78fb5812c7194cb7351348117a79ed9defe34b` |
| Model / kalibrasyon | venue-poisson-v3.1 / MODEL_NOT_CALIBRATED |
| Doğrulanmış geçmiş | 633 lig maçı. İki takım için 5/10/20 maç pencereleri ve beşer iç saha ve deplasman örneği. |
| Hedef bucket | sdfgdsgdg |
| Input SHA-256 | `23b9fb81b8a08b3c76737683de4e4bfcfa6626d1654bb446ce6ee918333b5ec9` |
| Snapshot SHA-256 | `bc0a1b99927f3c7a1847dd2cd3b385c27c2bd9bd9acb37a33e9c265eedd16437` |

Tam nesne anahtarı

    prematch-evidence/v1/season=2026-2027/league=de.bl1/date=2026-12-05/match=aa44741ed9634a32a00517734458065be72d5eb6884c7aec146503ff0963fc41/model=venue-poisson-v3.1/source=23b9fb81b8a08b3c76737683de4e4bfcfa6626d1654bb446ce6ee918333b5ec9.json

Yerel snapshot tekrar belleğe yüklenerek SHA-256 eşleşmesi doğrulandı. Ayrı OpenLigaDB maç sorgusu başlama saatini, takım sırasını ve sağlayıcı içerik SHA-256 değerini doğruladı. [OpenLigaDB maç kaydı](https://api.openligadb.de/getmatchdata/83259) · [OpenLigaDB lisansı](https://www.openligadb.de/lizenz)

## Yazım öncesi kontrol

| Kontrol | Sonuç |
|---|---|
| Maç başlamamış | PASS |
| Başlama zamanı doğrulanmış | PASS |
| Bundesliga kaynak lisansı | PASS |
| R2 geçmiş istatistikleri | PASS |
| Snapshot SHA-256 | PASS |
| Tek maç sınırı | PASS |
| Geçici R2 yetkisi | NOT_RUN |
| Tam nesne kısıtı | NOT_RUN |
| Kullanıcı yazma onayı | PENDING |
| Gerçek R2 PUT | NOT_RUN |

## Geçici erişim ve yazım sözleşmesi

- Pilot bugün için bir maçla sınırlı. Salt okunur planın bütçesi 296 R2 işlemi, kalan dört işlem kapsam ve geri okuma kontrollerine ayrılır. Uygulama oturumu kendi kalan okuma bütçesini izler. Daha geniş bir pilot ayrı onay gerektirir.
- Geçici erişim isteği hedef bucket ve yalnız tam nesne anahtarını gönderir. Eylem listesi GetObject, HeadObject ve PutObject ile sınırlıdır. Süre en fazla 900 saniye ve maç başlangıcını aşamaz. Önce salt okunur kaynakla kapsam dışındaki referans nesnenin varlığı doğrulanır. Yeni oturumdan o nesneye HEAD ve pilot klasöründe LIST isteklerinin reddedilmesi gerekir. Nasıl kısıtlandığı doğrulanamayan oturum kullanılamaz. Eylem listesi hesap tarafından reddedilirse geniş izin grubuna geçiş yapılmaz. Cloudflare API referansı eylem listesini belgeliyor. S3 rehberinde farklı bir destek notu bulunduğu için gerçek hesap doğrulaması zorunludur. [Cloudflare Temporary Credentials API](https://developers.cloudflare.com/api/resources/r2/subresources/temporary_credentials/methods/create/) · [Cloudflare S3 rehberi](https://developers.cloudflare.com/r2/api/s3/temporary-credentials/)
- Kullanıcı tam anahtarı ve snapshot SHA-256 değerini ayrıca onaylar. Bu değerler hem geçici oturum isteğinden hem de gerçek yazımdan önce doğrulanır. Uygulama ayrı OpenLigaDB GET isteğiyle kimliği, kaynak revizyonunu, maç durumunu ve başlama zamanını yeniden doğrular. Dosyadan geri yüklenen snapshot’ın SHA-256 değeri onayla birebir eşleşmelidir. Planın saat, kaynak revizyonu veya içeriği değişirse yeni onay gerekir.
- Koşullu PUT, mevcut nesnenin üzerine yazılmasını önler. Aynı anahtar ve baytlar doğrulanırsa işlem idempotent olarak raporlanır. Farklı içerik reddedilir. S3 LastModified değeri ve saniye hassasiyetindeki güvenli üst sınır başlama saatinden önce olmalıdır. PUT kabulü sonrası geri okuma kaybolursa sonuç kısmi olarak, PUT yanıtı kaybolursa belirsiz olarak kaydedilir. Silme veya üzerine yazma çağrısı yapılmaz.
- Sonraki gün plan_settlement, aynı anahtarı ve SHA-256 değerini salt okunur yükler. Açılış saati ve kaynak kimliği eşleştikten sonra OpenLigaDB FINAL skoru bağımsız R2 skoruyla karşılaştırılır. Sonuç kanıtı ayrı append-only kayıt olarak bellekte denenir.

## Çalıştırma

Backend dizininden, mevcut DAILY_ANALYSIS_READ_R2_* salt okunur ortam değişkenleriyle:

    python -m app.jobs.bundesliga_prematch_pilot --day 2026-12-05 --provider-match-id 83259 --output-dir <yeni-yerel-klasör>

Komut plan.json ile onaya bağlanan snapshot.json baytlarını kaydeder. load_plan aynı baytları SHA-256 kontrolüyle belleğe yükler. Bu giriş noktasında kimlik bilgisi üretme veya uygulama komutu bulunmaz.

**Üretim R2 PUT · NO-GO.** Cloudflare erişimi `CREDENTIALS_NOT_AVAILABLE` olarak kaydedildi. Geçici oturum ve canlı kapsam testleri `NOT_RUN`. Gerçek hesapta dar izin doğrulaması, ayrı kullanıcı onayı ve canlı LastModified geri okuması tamamlanmadı. PUT, SQL yazımı, migration, silme, cron ve tahmin yayını NOT_RUN. İzole testler yazım ve readback sözleşmesini doğrular.


## Güncel Cloudflare kısıtı — yerel imzalama

Cloudflare R2 Temporary Credentials belgeleri (16 Ekim 2026), **Temporary Credentials API'nin henüz `actions` listesini desteklemediğini** açıkça bildiriyor. Tam `GetObject`, `HeadObject`, `PutObject` izinlerini tek nesne için vermek üzere Cloudflare'ın tanımladığı **local JWT signing** yolunu kullan. Referans: https://developers.cloudflare.com/r2/api/s3/temporary-credentials/ ve https://developers.cloudflare.com/r2/examples/authenticate-r2-temp-credentials/ . API üzerinden eylem listesi gönderme yolu reddedilirse asla `object-read-write` gibi daha geniş bir scope'a otomatik düşme.

Bu PR'da `local_exact_object_session()` yerel HS256 JWT ile yalnız `bucket=sdfgdsgdg`, `actions=[GetObject,HeadObject,PutObject]` ve `paths.objectPaths=[tam onaylı key]` içeren en fazla 900 saniyelik token üretir; `scope` talep etmez, çünkü Cloudflare ikisini aynı anda reddeder. Geçici secret = JWT metninin SHA-256 özeti, `sessionToken=base64('jwt/'+signed_jwt)`. Anahtarlar yalnız güvenli yürütme işleminin belleğinde kalır. Kod, token'ı yazdırmaz; bir referans nesne HEAD ve LIST reddini canlı R2 erişiminde doğrulamadan yazıcı döndürmez. Ön onay key ve SHA-256 olmadan token üretmez.

**Canlı test yapılmadı:** Cloudflare yönetimi veya bucket yetkisi olan bir bağlı araç mevcut değil. Kullanıcının oluşturduğu Access Key ID ve Secret Access Key'i sohbete, GitHub Actions'a veya PR'a asla kopyalama. Güvenli yerel komut/operatör entegrasyonu hâlâ gerekli. 5 Aralık 2026 saat 20.30 TSİ geçtiyse Frankfurt–Werder Bremen planı da geçersiz olur ve yeni gün/maç seçilmelidir.
