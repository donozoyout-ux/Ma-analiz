# V4.8 tek maçlık Bundesliga sonuç pilotu

Pilot yalnız OpenLigaDB `83259` kaydını, Frankfurt – Werder Bremen takım sırasını ve 5 Aralık 2026 20.30 TSİ başlangıcını kabul eder. #134 işçisini ve koşullu Parquet/manifest arşivini kullanır. İlk maç önü nesnesi yalnız HEAD ve GET ile kontrol edilir. İzole PostgreSQL’de `5b31e6a2-90b1-570a-9fc3-69fd57eb49e9` ve sağlayıcı kimliği iki yönde doğrulanır. Uyuşmazlıkta ingest başlamadan `STABLE_UUID_CONFLICT` döner.

## İzole prova

Migrasyonları uygulanmış bir loopback `_test` veritabanını `V46_TEST_DATABASE_URL` üzerinden verin. Kaynak için mevcut salt okunur `DAILY_ANALYSIS_READ_R2_*` ortam değişkenlerini kullanın. Komutu backend dizininden boş bir çıktı yolu ile çalıştırın.

```text
python -m app.jobs.v47_final_pilot --output-dir <yeni-yerel-klasör>
```

OpenLigaDB açık bir bitiş işareti verene kadar `FINAL_PENDING` döner. Bağımsız kaynak için mevcut R2 okuyucusunun doğruladığı sürüm sabitlemeli manifest ile ham OpenFootball dosyasının SHA-256 değeri eşleştirilir. Aynı maç kimliği, takım sırası ve tarih için arşiv satırı ham kayda bağlanır. Ham kayıtta kesin `utcDate`, açık `matchIsFinished: true` ve eşleşen tam zaman skoru bulunması gerekir. Bir `score.ft` alanı veya arşivde türetilen `FINISHED` etiketi tek başına yeterli değildir. Ham kaynak bu alanları sunmuyorsa `FINAL_NOT_INDEPENDENTLY_VERIFIED` korunur. Eşleştirilmiş skorlar çelişirse `FINAL_SCORE_CONFLICT` döner.

Geçerli sonuç yerel PostgreSQL’de `FINAL` olur; rapor `RESULT_VERIFIED` gösterir. Çıktı o anda tam bir Parquet satırı ve yalnız bu UUID’ye ait manifest içerir. `plan.json` her nesnenin tam anahtarını, SHA-256 değerini, boyutunu ve salt okunur R2 mevcudiyet kontrolünü içerir. Arşivde çelişen nesne varsa önerilen yazım sayısı sıfırlanır. `PLAN_ONLY` durumunda üretim PUT gerçekleşmez. İki nesnenin her biri için ayrı onay, `If-None-Match: *`, SHA-256 metadata ve geri okuma zorunludur. Manifest planı, önce doğrulanması gereken Parquet anahtarını içerir.

## Salt okunur geçici kimlik sınaması

```text
python -m app.jobs.v47_final_pilot --output-dir <mevcut-plan-klasörü> --scope-kind parquet
python -m app.jobs.v47_final_pilot --output-dir <mevcut-plan-klasörü> --scope-kind manifest
```

Sınama, planın ve yerel dosyanın SHA-256 eşleşmesini kontrol ettikten sonra yalnız gerçek bir yerel terminalde maskeli giriş alır. Cloudflare JWT tek bucket, tek tam anahtar ve 180 saniye için `GetObject` ile `HeadObject` içerir. Kapsam dışı HEAD ile LIST reddedilmeli ve hedef GET ya tam içerik eşleşmesi ya da `404 NoSuchKey` vermelidir. Sınama oturum verilerini döndürmez. Canlı yazımın her anahtarı ve SHA-256 değeri için ayrı açık onay ve yeni kapsam doğrulaması gerekir.

## Üretim kapısı

Korner, sarı ve kırmızı kart, handikap ve açılış/kapanış oranları için bu fikstüre ait yeniden kullanım izni doğrulanmış veri bulunmadığında alanlar eksik kalır. #134’ün teknik veri ve retention kapıları korunur. Canlı cron, production SQL yazımı, sonuç PUT, otomatik tahmin yayını ve silme bu provaya dahil değildir.
