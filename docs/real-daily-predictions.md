# Gerçek günlük fikstür ve tahmin

Taban `codex/render-single-service` dalındaki `682c5e087b6b5cdc9373c3b77c21e4069967b7e3`. Ana sayfa AI Tahminleri sekmesiyle açılır. `GET /api/v1/predictions/daily` doğrulanmış hazır kayıtları kullanır. Hazır kayıt bulunmadığında gerçek fikstürleri ve izinli geçmişi birleştirerek salt okunur istatistiksel önizleme hazırlar. `GET /api/v1/fixtures/daily?day=YYYY-MM-DD` bültene maç kimliği, kaynak, saat ve varsa arşiv eşleşmesini verir.

## Salt okunur bulgular

5 Aralık 2026 TSİ gözleminde üretim sağlık uç noktası `CONNECTED` ve `openai/gpt-oss-20b` döndürdü. Üretimdeki günlük tahmin API’si `AWAITING_ANALYSIS`, 28 günlük R2 fikstürü, 0 istatistiksel kart ve 0 yayın raporladı. Aşağıdaki tablo yeni kodla, aynı üretim bucket’ında manifest ve Parquet kontrollerini çalıştıran salt okunur denetimden gelir. [Üretim sağlık yanıtı](https://ma-analiz-2.onrender.com/api/v1/health) · [Üretim tahmin yanıtı](https://ma-analiz-2.onrender.com/api/v1/predictions/daily)

| TSİ günü | Birleştirilmiş kaynak maçı | O günün R2 satırı | Herhangi bir ilgili günle R2 eşleşmesi | Kaynak saati |
|---|---:|---:|---:|---:|
| 3 Aralık | 0 | 0 | 0 | 0 |
| 4 Aralık | 1 | 0 | 1 | 1 |
| 5 Aralık | 25 | 28 | 25 | 6 |
| 6 Aralık | 22 | 20 | 22 | 2 |

- 4 Aralık Bayern München – Paderborn maçı saatli OpenLigaDB yanıtında 22.30 TSİ, R2/OpenFootball’da ise 5 Aralık tur gününde. Schalke – Dortmund ve Elversberg – Stuttgart maçları OpenLigaDB yanıtında 6 Aralık, R2’de 5 Aralık. Bu üç satır gerçek maç kaydının kaybolmasından değil, kaynakların farklı tarih hassasiyetinden kaynaklandı. OpenLigaDB tarihi kullanılır ve R2 anahtarı tarihsel bağlantı olarak ayrı kalır. Hoffenheim için iki açık isim varyantı lig bazında eşleşir. [Saatli üretim bülteni](https://ma-analiz-2.onrender.com/api/v1/source-bulletin)
- 3 Aralık için onaylı tarihli eşleşme görülmedi. Bu bulgu tüm liglerde hiç maç oynanmadığını kanıtlamaz. Belçika 2026–27 pininin en son ayrıştırılabilen kesin tarihi 20 Eylül 2026, Süper Lig 2026–27 kaynak lisansı engeli devam ediyor. Avrupa kupaları mevcut saatli bülten kapsamında kalır. Bu değişiklik onlara tahmin geçmişi atamaz.
- Tarih dört gün için İstanbul saatiyle kontrol edildi. Sezon `2026-2027`; üretim bucket’ı doğrulandı ve arşivli günlerin manifest ve Parquet SHA-256 değerleri okundu. Eski günlük arşiv endpoint’i boş yanıtı 15 dakika önbelleğe alabiliyordu. Bunun gözlenen farkın nedeni olduğuna dair kanıt yok. Boş ve kısmi yanıt artık 30 saniyede yenileniyor.
- Belçika, Süper Lig ve kupalar mevcut kaynak kapsamıyla değerlendirilir. OpenLigaDB saati açık kaynak yanıtından alınır. OpenFootball tarihli kayıtlarında saat `null` kalır. Fikstür kaynağı ve geçmiş R2 kaynağı kart üzerinde ayrı belirtilir. [OpenLigaDB veri lisansı](https://www.openligadb.de/lizenz)

## Gerçek 5 Aralık analizi

Yedi saniyelik geçmiş okuma bütçeli yerel API çağrısı 25 adaydan 16’sını analiz etti. Ana sayfa API’si en fazla 12 kart döndürdü ve dokuz Ligue 1 maçını geçmiş kanıtı bekleyenler arasında verdi. Soğuk okuma 12,09 saniye ve 99 R2 isteğiydi. Aynı süreçte 30 saniye içindeki tekrar 12 kartı önbellekten verdi ve R2 isteği sıfırdı.

Geniş salt okunur denetimde 25 adayın tamamı analiz edildi. İki takım için de yeterli son 5, 10 ve 20 maç gözlemi sırasıyla **24, 13 ve 13** karşılaşmada bulundu. Model **13** maçta uyumlandı. **12** maç asgari model örneklemini karşılamadı. 13 uyumlanmış maçın tamamı `MODEL_NOT_CALIBRATED` kaldı. Gerçek arşivde maç önü kesiminde erişilebilir sonuç sayısı Bundesliga 327, Premier League 398 ve Ligue 1 45 idi. Her ligin tarihsel holdout’unda, geçmiş hedeflerin kendi gün kesiminden önce yeterli eğitim gözlemi olan maç sayısı **0**. Dolayısıyla 1X2, 2,5 Alt/Üst ve KG Var/Yok için Brier, log loss ve kalibrasyon sonucu üretilemedi. Önceki sezon arşivlerinin bugünkü erişilebilirliği, geçmiş test günlerinde erişilebilir olduklarını kanıtlamaz.

Önizleme sabit maç günü kesimini ve arşiv makbuzunun gözlem zamanını kullanır. Kaynak başlama saati ile maç önü kanıtı ve model kalibrasyonu birlikte doğrulandıysa istatistiksel olasılık görünür. Yayımlanmış etiket için mevcut bağımsız ledger ve zaman kanıtı gerekir. Ana sayfa önizleme isteği Groq çağrısı yapmaz. Hazır arşiv kaydındaki doğrulanmış yorum gösterilebilir. Groq mock, kayıt tekilliği ve snapshot SHA-256 sözleşmeleri mevcut backend testlerinde çalışır.

## Tekrarlanabilir denetim

```sh
cd backend
python -m app.jobs.audit_real_daily --day 2026-12-05 --compare-day 2026-12-03 --compare-day 2026-12-04 --compare-day 2026-12-06 --history-seconds 65 --report real-daily-dryrun.json
```

Komut R2 erişim ayarlarını ortamdan veya `--r2-env-file` ile verilen yerel dosyadan okur. Arşiv okuma adaptörü LIST, HEAD ve GET kullanır. İzole günlük snapshot ve kayıt testleri sentetik örnekleri InMemoryObjectStore’da sınar. Yukarıdaki gerçek çalışma sayıları salt okunur üretim kaynağına aittir.

**Karar.** Salt okunur istatistiksel önizleme GO. Gerçek yüzdelik tahmin ve otomatik yayın NO-GO. Sıradaki somut üretim adımı, izinli sonuçları düzenli ve zaman damgalı arşivde toplamak ve gerçek holdout ölçümünü tekrarlamaktır. Saat kanıtı bulunmayan kaynaklar için ayrı lisanslı eşleşme gerekir. Yazma kapsamı ve yayın ledger’ı ancak bağımsız onaydan sonra etkinleştirilir.
