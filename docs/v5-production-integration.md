# MA-ANALİZ V5.0 üretim entegrasyonu

Denetim tarihi 5 Aralık 2026 (TSİ). Karar **NO-GO**.

## Canlı servis ve GitHub dalı

- Render `Ma-analiz-2` canlı deploy'u `dep-dc9rdibrjlhs73fvo3p0`, GitHub `codex/render-single-service` HEAD'i ile aynı SHA'da `2b2164b48fdcf24bb70111e9092d829dfe1a957a`. Deploy 10:04 TSİ'de tamamlandı. Render otomatik deploy kapalı. [Render deploy](https://dashboard.render.com/web/srv-dbu6sc0jo6nc738c8dqg/deploys/dep-dc9rdibrjlhs73fvo3p0) · [GitHub commit](https://github.com/donozoyout-ux/Ma-analiz/commit/2b2164b48fdcf24bb70111e9092d829dfe1a957a)
- Liveness ve frontend–API transport readiness HTTP 200 döndürdü. Uygulama sağlık ucu PostgreSQL, R2 ve Groq için `CONNECTED` bildirdi. Groq model erişimi için sağlık kanıtı var. Bu denetimde canlı üretim isteği gönderilmedi. Worker alanındaki `FAILED`, en son SQL job satırının durumudur. Toplama ve yayın zincirinin düzenli çalıştığını doğrulamaz. [Canlı servis sağlığı](https://ma-analiz-2.onrender.com/api/v1/health)
- Dashboard servisi Free planda ve özel HTTP health check yolu boş. Blueprint'te `mac-analiz-single`, `1c-2g` ve `/health/live` tanımlı. Blueprint'i Dashboard'a uygulamak kapasite ve sağlık kontrolü değişikliği olur. [Render sağlık denetimleri](https://render.com/docs/health-checks)

## Açık PR ve production farkları

Denetimde 48 açık PR vardı, 46'sı draft. Her açık head canlı SHA ile commit grafiği ve patch eşdeğerliği üzerinden karşılaştırıldı. Aşağıdaki kapsam iki dalın merge-base farkına ve mevcut üretim özelliklerine dayanır. [Açık PR listesi](https://github.com/donozoyout-ux/Ma-analiz/pulls)

| PR | Production farkı ve örtüşme |
| --- | --- |
| #137 | İsteğe bağlı Groq yorumu, saatlik bütçe ve kapalı varsayılan. Production HEAD'in üstünde 8 commit ve 7 dosya. Production'da Groq sağlayıcısı, kanıt kontrolü ve arşiv yorumu okuma var. İsteğe bağlı yorum giriş noktası ayrı PR'da. |
| #129, #130 | Kartlardaki AI tahmini ve R2 okuma/kalibrasyon iyileştirmeleri mevcut günlük kartlar, kanıt kapıları ve doğrulanmış okuma önbelleğiyle örtüşür. Aday branch patch'leri production grafiğinde bulunmuyor. |
| #131 → #132 | Maç önü kanıt ve kalibrasyon arşivi ile bunun tek maçlık Bundesliga R2 pilotu. İkinci PR birincinin üzerinde. Bu aday mevcut yayın makbuzu okumasını kullanır. |
| #133 → #134 → #135 → #136 | Tek bir iç içe FINAL uzlaştırma zinciri. Arşiv provası, günlük sonuç otomasyonu, tek maç pilotu ve bağımsız FINAL kanıtı üst üste ekleniyor. V5 bunları devralmadan mevcut kanıt sınırını koruyor. |
| #104, #108, #109, #112, #114 | Önceki maç merkezi, salt okunur uzlaştırma, FINAL ve release denetimleri. Production'daki maç merkezi ve retention güvenlik kontrolleriyle işlevsel örtüşme var. Bu head'ler geride kalmış tabanlardan ayrılıyor. |
| #111, #113 | Aynı Goaloo korner/kart pilotunun iki hattı. Sentetik pilot kanıtı gerçek maçların teknik kapsamını doğrulamıyor. |
| #71, #77, #97, #98 | Tahmin kayıt defteri, UI entegrasyonu ve kanıt kapısının farklı tabanlara yayılan sürümleri. Production V3 yayını için R2 nesnesi ve SQL makbuzu eşlemesi mevcut. V4 kayıt defteri dalları farklı modeller getiriyor. |
| #86, #88, #89, #92 | Sezon dilimleri, analiz, takım performansı ve lig kartları. #92'nin tek patch'i canlı geçmişte eşdeğer. Diğer üç PR'ın eski başlıklarında bulunan özellikler production'da ilerlemiş hâlleriyle kısmen örtüşüyor. |
| #51, #52, #54, #56, #58, #60, #61, #62, #67, #72, #73, #74, #75, #106, #107 | Bundesliga keşif/arşiv, archive UX, offline istatistik ve retention çalışmalarının ayrışan tabanları. #54'ün `main` head'i production'dan 147 commit geride ve 39 commit ileride. Dal farkı ayrı çözümleme gerektiriyor. |
| #2, #6, #18, #24, #28, #30, #57, #68, #69 | Eski keepalive, tarama, mobil, kaynak teşhis ve Stitch zincirleri. Keepalive ve Stitch canlı uygulamada farklı sürümlerde mevcut. #69, #68'in üstünde. Bu başlıklar V5'te birleştirilmedi. |

## Canlı bülten ve maç kimliği

- 5 Aralık bölümünde R2 28 satır bildirdi. Tarih kayması ve aynı maçın kaynak eşlemesi uygulandıktan sonra birleşik kaynak yanıtı 25 farklı maç kimliği, 19 saat bilgisi olmayan arşiv fikstürü ve OpenLigaDB kaynaklı 6 saatli Bundesliga maçı döndürdü.
- PostgreSQL operasyonel havuzu 6 aynı gün Bundesliga kaydı ve önceki günden bir tamamlanmış maç döndürdü. Canlı GET yanıtlarının aday kodla yerel uzlaştırmasında 6/6 kayıt aynı OpenLigaDB native ID, sezon, lig, takım sırası ve kickoff üzerinden eşleşti. `83258` için mevcut Freiburg–Hoffenheim takım takma adı uygulandı. Program çakışması sıfırdı. SQL kapsamı farklı liglerin R2 tarih bölümlerinin toplamından bağımsızdır.
- Adayın SQL okuması TSİ gün aralığı, salt okunur transaction ve 500 satır sınırı kullanıyor. Bağlanan maçlar arşiv veya kaynak kimliğini koruyor ve SQL UUID'siyle kayıt detayına bağlanıyor. Sağlayıcılar arasında isim benzerliğiyle eşleşme yapılmıyor. SQL'e özel kayıtlar kapsam sayısında görünür. Kaynağın doğrulanmış kickoff değeri korunur, çakışmalı maç yaklaşan görünümünden çıkar.
- Süper Lig 2026–27 kapsamı `BLOCKED_SOURCE_LICENSE`. Bu gözlemde Belçika için `SOURCE_DATES_EXHAUSTED` geldi. Eksik sezon kaynağı veya bilinmeyen saatin yerini tahmini veri almıyor. [Günlük fikstür GET](https://ma-analiz-2.onrender.com/api/v1/fixtures/daily?day=2026-12-05) · [SQL maç GET](https://ma-analiz-2.onrender.com/api/v1/matches?limit=500)

## Analiz, Groq ve yayın

- Günlük kart, ortak maç detay rotasında istatistiksel analizi otomatik açar. Arşivdeki gün ve doğrulanan fikstür günü aynı olduğunda hazır snapshot, hesaplama öncesi kimlik ve sağlama toplamıyla okunur. Tarihi kaymış bir maç eski günün snapshot'ını kullanmaz. Son 5/10/20 örneklemlerinin tarihleri ayrı gösterilir. Ev ve deplasman formu, gol ve izinli korner/kart kapsamı mevcut analiz motorundan gelir.
- Genel Bakış arşiv kayıtlarının yanında henüz arşiv kaydı olmayan maçların istatistiksel önizlemesini gösterebilir. Yayın etiketi için R2 nesnesinin SQL makbuzu ve kickoff öncesi commit zamanı birbirini doğrular. Kaynak saatinin geriye alınması veya program çakışması durumunda yayımlanmamış model seçimi kaldırılır.
- Canlı feed gözlemi 11 istatistiksel önizleme, 9 hazırlanamayan maç ve 0 yayımlanmış tahmindir. Sayılar gözlem anına aittir. Groq doğrulanmış kanıt üzerinden mevcut worker'da çalışır. Model veya sağlayıcı erişilemediğinde istatistiksel akış devam eder. Düzenli production AI üretimi ve yayın zinciri bu denetimde kanıtlanmadı. [Günlük tahmin GET](https://ma-analiz-2.onrender.com/api/v1/predictions/daily)

## Scheduler ve retention

- GitHub varsayılan dalı `main` ve gözlenen cron çalışmaları `4dc074a8b63437c4f7bc3b5e79c392fba2d0e992` sürümünden yürüdü. Son bakılan retention çağrısı ve watchdog freshness adımı başarısız, önceki retention çağrısı başarılı. Logların kök nedeni doğrulanmadı. [Retention çalışması](https://github.com/donozoyout-ux/Ma-analiz/actions/runs/47527149854) · [Watchdog](https://github.com/donozoyout-ux/Ma-analiz/actions/runs/47512876812)
- Aday tanımında `AUTO_RETENTION_DELETE_ENABLED=false` ve `OPERATIONAL_DELETE_ENABLED=false` sabit. `render.yaml` aynı iki değeri zaten kullanıyor. Canlı Render env anahtarlarının varlığı görüldü. Değerler bağlayıcıda görünmüyor. `main` üzerindeki saatlik auto adımı hâlâ repository variable'ını okuyor. Yetkili API çağrısı bu değişken için 404 döndürdü, dolayısıyla etkin durum doğrulanmadı. GitHub schedule tanımlarının üretim dalıyla ayrışması sürüyor. [Varsayılan dal workflow'u](https://github.com/donozoyout-ux/Ma-analiz/blob/4dc074a8b63437c4f7bc3b5e79c392fba2d0e992/.github/workflows/retention-scheduler.yml)
- Actions operasyonel yaş eşiği 48 saat. Blueprint'teki 14 günlük aktif durum ve 30 günlük odds/job tarihçesi süreleri farklı ayar ve veri alanları. Önceki 32 saat hazırlık raporları etkin bir retention politikası kanıtı sağlamıyor. Salt okunur collector, yayın worker'ı ve arşivli retention ayrı işler.
- Bu teslimatta production deploy, PostgreSQL DELETE, production R2 yazımı veya scheduler tetiklemesi yapılmadı. Yerelde iki silme bayrağı kapalıydı. NO-GO nedenleri canlı scheduler hataları, etkin silme bayraklarının canlı doğrulamasının eksikliği, gerçek yayın/readback zincirinin doğrulanamaması ve Süper Lig kaynak engelidir.

## İzole doğrulama

- Backend suite 1.042 başarılı ve 17 atlandı. Yerel PostgreSQL ve bellek içi nesne deposu korner kanıtı, teknik veri eksikliği ve salt okunur retention akışında kullanıldı.
- Günlük maç kimliği → analiz worker → sürümlü snapshot → API readback zinciri sentetik arşivde çalıştı. Aynı girdinin ikinci çalıştırması tek nesneyi ve aynı plan hash'ini korudu. Ayrı Groq mock testi aynı girdi için tek yorum isteği ve tek tahmin nesnesi kullandığını doğruladı.
- Frontend build, typecheck ve 157 Node testi başarılı. Chromium 390, 768, 1440 ve 1920 px genişliklerinde snapshot/hazır hesap farkı, boş akış, yayın kartı, fikstürden detay geçişi, geçmiş maç filtresi, hata/yeniden deneme ve yatay taşma kontrolleri geçti. 1920 px testinde zaman aşımı da doğrulandı. Tarayıcı testleri sentetik API yanıtlarıyla, canlı denetim production GET yanıtlarıyla yürütüldü.
