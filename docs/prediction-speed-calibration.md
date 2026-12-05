# Maç tahmini okuma performansı ve kalibrasyon

5 Aralık 2026 · PR #129 tabanı **f9d799c8d014493149e3a1e2bb399281aaafd0e9**. Karşılaştırma, yerelde çalışan aynı API gerçek R2 arşivine salt okunur bağlanarak yapıldı.

## Ölçümler

| Kontrol | Önceki rapor | #129 tekrar ölçümü | Bu dal |
|---|---:|---:|---:|
| Gerçek maç | 25 | 25 | 25 |
| İstatistiksel önizleme | 16 | 16 | 25 |
| Kalibre edilmiş tahmin | 0 | 0 | 0 |
| Ligue 1 geçmişi okunabilen maç | 0/9 | 0/9 | 9/9 |
| İlk R2 okuması | 118 | 115 | 96 |
| İlk API süresi | 11,7 sn | 11,27 sn | 6,74 sn |
| Cache HIT R2 | 0 | 0 | 0 |
| Cache HIT süre | Ölçülmedi | 23,8 ms | 26,0 ms |

Üçer soğuk ve hemen ardından üçer sıcak istek ölçüldü. Tablo HTTP istemcisi çevrim süresinin medyanını gösterir. En yakın sıra yöntemiyle soğuk p95 13,96 → 9,35 sn, sıcak p95 28,9 → 46,3 ms oldu. Üç örnekle p95 gözlenen en yüksek değerdir. Yeni koşuda model hesaplaması medyan 750 ms sürdü. R2 istemcisindeki ağ çağrısı sayımları API sayaçlarıyla eşleşti. Soğuk medyanın LIST/HEAD/GET dağılımı 12/51/52 → 16/0/80. Yeni koşudaki 96 okumanın 83'ü geçmişe ait. Önceki rapora göre toplam R2 okuması %18,6, soğuk medyan %42,4 azaldı. Sıcak istekte R2 okuması ve model hesaplaması sıfır kaldı.

Her soğuk koşudan önce bülten, fikstür, arşiv indeksi ve kaynak katalog önbellekleri temizlendi. Sıcak istek aynı tarih ve önbellek nesliyle hemen çalıştırıldı. GitHub ve OpenLigaDB istekleri API süresine dahil, R2 sayacının dışında. Ağ ve kaynak yanıt süreleri koşular arasında değişti.

## Arşiv ve kalibrasyon

- Günlük parçanın içeriği, SHA-256 metadata'sı ve zaman makbuzu tek sınırlı GET yanıtından doğrulanır. Liste makbuzu ayrıca boyut, ETag ve R2 zaman hassasiyetiyle eşleştirilir. Saniye hassasiyetindeki GET makbuzu için gözlem zamanının güvenli üst sınırı kullanılır.
- Legacy ve tarihli manifest envanterleri aynı lig/sezon LIST çağrısını paylaşır. Bülten hazır tahmin kaydını önce doğrular. Eksik maçların geçmişini lig/sezon düzeyinde paylaşır. Güncel ve önceki iki izinli sezon için tarihli manifest bütçesi sırasıyla 18, 5 ve 3 nesnedir. Bir güne ait sürümler birlikte değerlendirilir. Lig başına ağ bütçesi 140 R2 çağrısıdır.
- Onaylı Ligue 1 kataloğu skor içeren günleri önceliklendirmek için fikstür çağrılarıyla eş zamanlı alınır. Eğitim girdisi olarak yalnız SHA-256 doğrulanmış R2 satırları kullanılır. Bu örnekte okuma bütçesi 45 güncel, 25 önceki ve 23 eski Ligue 1 skoru sağladı. Dokuz maçın tamamında iki takımın son beş maç gol özeti vardı. Sekiz maçın Poisson örneklemi yetersizdi. Bir maç model örneklemi eşiğini geçti ve kalibrasyon eşiğini geçmedi.
- Aynı skor tekilleştirilir ve en eski kanıtlı gözlem korunur. Çelişkili skor veya farklı maça işaret eden mükerrer ID ilgili okumayı durdurur. Gelecek tarihli sonuçlar ve maç önü kesiminden sonra gözlemlenen skorlar modele giremez.
- R2 indeks ve bülten anahtarları lig, sezon, tarih, onaylı kaynak revizyonu ve sabit 30 saniyelik nesli kullanır. Doğrulanmış sezon girdisi anahtarına liste makbuzlarının kimliği de girer. Bülten anahtarında model sürümü vardır. Kısmi altyapı hataları ve boş bültenler en fazla 5 saniye tutulur. Aynı anda gelen on istek tek ilk hesaplamayı paylaşır. Maç başlama sınırında süresi dolan seçimler cevap kopyasında ve açık kartta gizlenir.
- Groq açıklaması ancak doğrulanmış hazır kayıttaki kanıt metniyle eşleşirse gösterilir. Bu okuma yolunda canlı Groq çıkarımı yapılmaz.

Tam R2 holdout denetiminde 5 Aralık maç önü kesiminden önce görülebilen skor sayıları:

| Lig | 2024–25 | 2025–26 | 2026–27 | Güncel kaynak ve örneklem |
|---|---:|---:|---:|---|
| Bundesliga | 306 | 294 | 33 | 5 Aralık'ta 6 saatli fikstür, 6 model örneklemi yeterli |
| Premier League | 380 | 353 | 45 | 10 tarihli fikstür, 8 model örneklemi yeterli, saat alanı boş |
| La Liga | 370 | 365 | 64 | İncelenen gün doğrulanmış fikstür bulunmadı |
| Serie A | 380 | 380 | 50 | İncelenen gün doğrulanmış fikstür bulunmadı |
| Ligue 1 | 306 | 306 | 45 | 9 tarihli fikstür, 9 son-beş özeti, 1 model örneklemi yeterli, saat alanı boş |
| Belçika Pro League | 313 | 121 | 1 | Güncel onaylı katalogda 62 fikstür ve 1 skor var, 21 manifest 7 Ağustos–20 Eylül ile sınırlı |
| Süper Lig | 338* | 90* | Engelli | 2026–27 kaynak/lisans engeli |

\* Eski Süper Lig için üretim arşivinin kaynak bildirimli skor sayılarıdır. Güncel holdout kapsamına alınmadı. Belçika'nın 2025–26 arşivi de kısmi. Belçika'nın mevcut OpenFootball depo HEAD'i onaylı revizyonla aynı. Ayrı football.json adayının Belçika ve Türkiye 2026–27 dosyaları 404 verdi. OpenLigaDB'nin 2026 lig kataloğunda bu iki futbol ligi bulunmadı. [Belçika kaynağı](https://github.com/openfootball/belgium/blob/1166d3c9c5725aec01e1bbeaa20f6467e39ddbb8/2026-27/be1.txt) · [OpenLigaDB lisansı](https://openligadb.de/en/license)

Mevcut venue-poisson-v3.1 modelinin kronolojik 60/40 ayrımı, pazar başına en az 80 maç, her sonuç sınıfı için en az 12 örnek, en çok 0,08 kalibrasyon hatası ve frekans taban çizgisine karşı Brier/log-loss kapıları korundu. Tam arşivde altı izinli ligin her birinde maç önü eğitim gözlemi eşiğini karşılayan holdout örneği **0**. Daha sonra yüklenmiş arşiv skorları eski maçların maç önü verisine dahil edilmedi. Üç pazarın da gerçek Brier, log-loss ve kalibrasyon hatası hesaplanamadı. 5 Aralık örneğinde seçim veya model yüzdesi sunulabilen gerçek maç **0**. Kısmi günlük indeks yalnız istatistiksel önizleme için kullanılır.

Tam denetimi backend dizininden çalıştırın.

    python -m scripts.audit_prediction_calibration --day 2026-12-05 --env-file <yerel-env-yolu>

## PostgreSQL ve yayın

Üretimdeki sistem durumundan PostgreSQL ve Groq CONNECTED okundu. Aktif kayıtların salt okunur Maç Merkezi isteği HTTP 200 döndü. Bu çalışma ortamından doğrudan veritabanı erişimi doğrulanamadı. Kod üzerindeki salt okunur havuz bir bağlantı ve en fazla bir taşma bağlantısı kullanır. Bağlantı zaman aşımı 3 sn, havuz bekleme sınırı 2 sn, işlem sorgu sınırı 4 sn. Ledger okuması yalnız kalibre edilmiş hazır bir kayıt yayın kanıtı gerektirdiğinde istekte bir defa çalışır. Tablo varlığı sorgusu ve gerekirse tek günlük toplu SELECT yürütür. Gerçek örnekte her iki cache durumunda da ledger okuması 0. [Üretim sistem durumu](https://ma-analiz-2.onrender.com/api/v1/system/status)

**Yayın kararı · NO-GO.** Kartlar, zaman sınırı, kaynak doğrulaması ve salt okunur istatistik sunumu taslak incelemeye hazır. Gerçek model seçimi için maç öncesinden kaydedilmiş yeterli holdout kanıtı ve doğrulanmış saat kapsamı gerekiyor. Ligue 1'in sekiz maçında model örneklemi yetersiz, Belçika güncel fikstür kapsamı tükenmiş ve Süper Lig 2026–27 lisans engelinde. Soğuk örneklerin p95'i 9,35 sn.
