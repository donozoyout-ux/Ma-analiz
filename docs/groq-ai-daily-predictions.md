# Groq ve günlük maç tahmini

Taban `codex/render-single-service` dalındaki `3f6d9af` commit’i. Ana sayfa [PR #122](https://github.com/donozoyout-ux/Ma-analiz/pull/122) ile gelen AI Tahminleri sekmesiyle açılır. `GET /api/v1/predictions/daily` arşivdeki analizleri ve varsa doğrulanmış yayın makbuzlarını okur. Geçici `predictions` tablosundaki paper kayıtları ana sayfa yayın akışına girmez.

## Kaynak, zaman sınırı ve kalibrasyon

Worker, günlük bültenin doğruladığı OpenFootball tarih, maç ve lisans makbuzlarını kullanır. Bundesliga, Premier League, La Liga, Serie A, Ligue 1, Belçika Pro League ve izinli Süper Lig sezonları kapsamdadır. Türkiye için 2026–27 kaynak lisansı engeli devam eder. Skoru zaten bildirilmiş maçlar üretimden çıkarılır. Betimleyici analiz yalnız İstanbul saatiyle maç gününün 00.00 kesiminden önce R2’de mevcut, doğrulanmış geçmiş skorlardan hesaplanır. Son 5, 10 ve 20 pencereleri bağımsızdır. İsteğe bağlı salt okunur SQL bağlantısı, aynı kullanım izniyle doğrulanmış korner ve kart verisini mevcut günlük analiz makbuzuna ekler.

`STATISTICAL_ONLY` yolu mevcut iç saha/deplasman ve lig bazlı Poisson yöntemini kullanır. Fit için en az 30 lig maçı ile ev sahibi ve deplasman takımları için en az beş ilgili saha örneği gerekir. 1X2, 2,5 gol ve KG pazarları ayrı değerlendirilir. Benzersiz maç günlerinin ilk yüzde 60’ı eğitim, kalan günler tutulmuş test kümesidir. Tutulmuş hiçbir maç kendi veya diğer tutulmuş maçların eğitimine girmez. Her test tahmini yalnız o günkü kesimden önce erişilebilir eğitim satırlarını kullanır. R2 skorları doğrulanmış kaynak bildirimidir. Bu çalışma bağımsız resmî FINAL doğrulaması veya isabet iddiası üretmez.

Bir pazar için en az 80 test maçı, her sonuç sınıfından en az 12 örnek, en fazla 0,08 ağırlıklı kalibrasyon hatası ve hem Brier hem log loss'ta eğitim frekanslarından gelen referansı geçme veya eşitleme şartı vardır. Başarısız pazarda olasılık dönmez. Yetersiz örneklem `INSUFFICIENT_DATA`, kalibrasyon eşiğine ulaşamayan model `MODEL_NOT_CALIBRATED` döndürür. Oran ve değer hesabı, kupon ve yayın dışı isabet iddiaları günlük akışa girmez.

## Groq ve kanıt doğrulaması

Sağlık kontrolü tek bir `GET /models` isteğiyle erişimi ve yapılandırılmış modelin listede bulunmasını doğrular; aynı yapılandırma 60 saniye önbelleğe alınır. 401, 403, 429, timeout ve model bulunamaması ayrı makine kodlarıdır. API anahtarı ve sağlayıcı hata gövdesi dışarı verilmez. [Groq model ve şema dokümantasyonu](https://console.groq.com/docs/structured-outputs)

Groq, Türkçe yorumun bölümleri için yalnız sağlanan kanıt kimliklerini seçer ve sıralar. Görünen cümleleri sunucu, doğrulanmış istatistiklerden oluşturur. Kimliğin bölüm için izinli olması ve benzersizliği ayrıca kontrol edilir. Bu şekilde modelin uydurduğu metin, sayı, oran, kart veya olasılık kartlara ulaşmaz. Sağlayıcı hatası istatistiksel kaydı korur. Bir dry-run en fazla beş Groq isteği kabul eder. 401, 403, 429 veya model bulunamadığında kalan istekler kesilir. Ana sayfa isteği Groq çağrısı yapmaz.

## Hesaplama, kayıt ve yayın

```sh
cd backend
python -m app.jobs.daily_prediction_worker --dry-run --day 2026-12-03 --report daily-predictions.json
```

Salt okunur R2 için mevcut `DAILY_ANALYSIS_READ_` kimlik bilgileri kullanılır. Teknik veri için `DAILY_ANALYSIS_READ_DATABASE_URL` isteğe bağlıdır. Groq çıkarımı ancak operatör açıkça `--with-groq` eklediğinde yapılır. Rapor incelenen ve uygun maç, istatistiksel kayıt, kalibre edilen tahmin, AI yorumu, atlama nedenleri, yeniden kullanılan kayıt, R2 çağrısı ve AI çağrısı sayılarını içerir. `INSUFFICIENT_DATA` veya `MODEL_NOT_CALIBRATED` nedeni, betimleyici kayıt hazırlanabilse bile olasılık üretiminin atlandığını belirtir.

Worker mevcut günlük analiz snapshot’ını ve onunla ilişkili tahmin JSON’unu bellek içi depoda hazırlar, SHA-256 geri okuması yapar. Tahmin anahtarı `daily-predictions/date=<gün>/match=<maç-sha256>/model=<model>/input=<girdi-sha256>.json` biçimindedir. Aynı anahtardaki doğrulanmış kayıt okunarak hesaplama ve Groq isteği tekrarlanmaz. Farklı girdi veya model önceki kaydı korur. Ayrı yayın adımı izole PostgreSQL geçici tablosunda test edilir. Hazır kayıt `UNPUBLISHED` kalır. Üretimdeki salt okunur API ancak aynı R2 içeriğinin SHA-256 değerine bağlı ledger kaydını, kaynak başlama saatini ve başlama öncesi veritabanı commit zamanını doğruladığında **Yayımlanmış tahmin** etiketi verir. Arşiv nesnesinin zaman kanıtı da yayın makbuzundan önce olmalıdır. Tarih bilgisi başlama saatinin yerini tutmaz. `daily_prediction_v3_ledger` için önceden hazırlanan SQL bu değişiklikte etkinleştirilmez.

Başlangıçta üretim yazma ve zamanlama işlemi yoktur. Gerçek yayın ayrı yazma onayı, etkin ledger ve onaylanmış commit zamanı kanıtı, doğrulanmış başlama saatleri, yeterli arşivli maç öncesi örneklem ve kalibrasyonu geçen pazar gerektirir. Bugünün canlı R2 bülteni ve Groq sağlık yanıtı ayrı gözlemlenir. CI’daki maç, Groq yanıtı ve yayın ledger senaryoları sentetiktir.
