# V4.6 Bundesliga günlük sonuç provası

V4.6, #133 üstündeki PostgreSQL ve sonuç arşivi akışını kullanır. #132 ayrı duran maç önü pilotudur. O pilotun `prematch-evidence/v1` nesnesi bu işçi tarafından açılmaz veya değiştirilmez. İşçi mevcut analiz modülüyle yalnız başlama saati gelecekte doğrulanmış maçlara bellek içi analiz snapshot’ı hazırlar.

## Operatör provası

Yeni geçişi yalnız izole, loopback üzerinden ulaşılan ve adı `_test` ile biten bir PostgreSQL veritabanına uygulayın. Prova, üretim bağlantı değişkenini otomatik kullanmaz. R2 kaynak erişimi için özel salt okunur ortam değişkenleri `DAILY_ANALYSIS_READ_R2_*` kullanılır.

```bash
python -m app.jobs.v46_daily_results --rehearse --day 2026-12-05
```

Komuttan önce `V46_TEST_DATABASE_URL` tanımlanmalıdır. Arşiv hedefi `InMemoryObjectStore` ve sonuç `VERIFIED_IN_MEMORY` ile sınırlıdır. `analysis_ready` yalnız bu provada doğrulanmış arşiv için döner. Model durumu `MODEL_NOT_CALIBRATED` olarak kalır.

## Kaynaklar ve arşiv

- OpenLigaDB fikstür kimliğini, takım sırasını, başlangıcı, kaynak gözlem zamanını ve ham maç içeriğinin SHA-256 değerini sağlar. Başlangıcın geçmiş olması tek başına canlı maç kanıtı sayılmaz. Açık bitiş işareti olan geçerli skor önce `SOURCE_REPORTED` olarak tutulur.
- İkinci kanıt, mevcut sürüm sabitlemeli R2 OpenFootball okuyucusundan gelir. İstanbul günü, lig, sezon ve ev sahibi/deplasman sırası birebir eşleşir. İki skorun da maç başlangıcından sonra gözlendiği ve kaynak izinleri kontrol edilir. Eksik eşleşme `FINAL_NOT_INDEPENDENTLY_VERIFIED`, çelişen skor `FINAL_SCORE_CONFLICT` üretir.
- Korner ve kartlar yalnız mevcut doğrulanmış teknik gözlem kayıtlarından aktarılır. Kaynağı, lisansı, zamanı veya sayısı yetersiz satırlar arşiv hazırlığını durdurur. Açılış ve kapanış oranları ile handikap için bu provada onaylı kaynak yoktur.
- PostgreSQL deponun ilk doğrulanmış sonuç kanıtını saklar. Günün tüm sonuçları uygun olduğunda Parquet, kaynak kanıtı ve gün manifesti koşullu yazım provasıyla üretilir. İçerik SHA-256, metadata, satır sayısı ve PostgreSQL satırlarıyla birebir geri yükleme kontrol edilir. Manifest başka bir içeriğe işaret ediyorsa prova durur.

## Çalıştırma ve yeniden deneme

Zamanlayıcı onaylandığında İstanbul takvim gününü açık argüman olarak vermeli. Sabah fikstür ve maç önü provası, maç saatleri çevresinde durum kontrolü, ardından gün sonu uzlaştırması aynı günlük işi çağırır. Ertesi gün geciken bağımsız sonuç için önceki tarih tekrar verilebilir. Gün aralığı bugün ve önceki üç günle, dış kaynak okuma bütçesi 300 işlemle sınırlıdır. Gün başına PostgreSQL advisory lock aynı güne ait iki işçinin paralel ilerlemesini önler.

Fikstür ingest ayrı işlemde tamamlanır. Arşiv kesintisinde doğrulanmış SQL kanıtı korunur. Bir sonraki prova mevcut Parquet’i doğrulayıp eksik manifesti tamamlayabilir. Kota aşıldığında aynı kota penceresinde otomatik tekrar yapılmaz. Süreç yeniden başlarsa PostgreSQL kilidi serbest kalır ve yeni süreç kalıcı kota ile doğrulama kanıtını görür.

Bu PR üretim cron’u kaydetmez. PostgreSQL/R2 üretim yazımı, tahmin yayını ve silme kapalıdır. Mevcut retention bayrakları değişmez.
