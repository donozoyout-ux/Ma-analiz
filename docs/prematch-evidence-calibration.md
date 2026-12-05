# Maç önü kanıtı ve günlük kalibrasyon

5 Aralık 2026 · Taban [PR #130](https://github.com/donozoyout-ux/Ma-analiz/pull/130), HEAD 70dd3aa82a6fea91ea41ccc4f02f3f971e2488b3. Tahmin modeli venue-poisson-v3.1.

## Gerçek kaynaklı kuru çalıştırma

| Kontrol | Ölçüm |
|---|---:|
| Doğrulanmış gün fikstürü | 25 |
| Doğrulanmış başlama saati | 6 |
| Oluşturulan ve SHA-256 ile geri okunan snapshot | 6 |
| Tekrarda yeni snapshot | 0 |
| Tekrarda yeniden kullanılan snapshot | 6 |
| Arşivdeki gerçek maç önü snapshot ve holdout örneği | 0 |
| Kalibrasyonu geçen pazar ve gerçek tahmin | 0 |
| Groq çağrısı | 0 |
| İlk çalıştırmanın R2 okuması | 35 |

Altı saatli maç Bundesliga’ya aitti. Premier League’in 10 ve Ligue 1’in 9 maçında tarih doğrulandı, başlama saati doğrulanamadı. La Liga ve Serie A’da o gün doğrulanmış fikstür dönmedi. Belçika Pro League’in güncel kaynak kapsamı 20 Eylül 2026’da tükendi. #130’un salt okunur alternatif kaynak denetiminde ek kapsam doğrulanmadı. Süper Lig 2026–27 kaynak ve lisans engeli altında. [Kaynak kapsamı denetimi](./prediction-speed-calibration.md)

4 Aralık sonuç birleştirme kuru çalıştırmasında bir bitmiş gerçek fikstür incelendi. Önceden arşivlenmiş maç önü kanıtı olmadığından eşleşen kanıt-sonuç kaydı sıfırdı. Sonuç birleştirme ve çelişki reddi ayrıca kontrollü testte çalıştırıldı.

## Snapshot örneği

FC Augsburg – 1. FC Köln için gerçek kaynak verisinden, yalnız yerel bellek hedefinde üretilen örnek.

| Alan | Değer |
|---|---|
| Maç kimliği | 64b84876-898a-57a8-babe-b5aa93f66387 |
| Lig / sezon | de.bl1 / 2026-2027 |
| Kaynak gözlemi | 5 Aralık 2026 11:28:54 TSİ |
| Model veri kesimi | 5 Aralık 2026 00:00:00 TSİ |
| Üretim ve bellek arşiv geri okuması | 5 Aralık 2026 11:28:56 TSİ |
| Doğrulanmış başlama | 5 Aralık 2026 17:30 TSİ |
| Kaynak / lisans | OpenLigaDB / ODbL 1.0 |
| Kaynak revizyonu · maç kaydı SHA-256 | dad91b8439f04b108fa42f4d7d94f0f0df3481dbcf3a21c446bab6bb99c456cc |
| Kanıtlı model girdisi | 633 lig skoru, iki taraf için 10 iç saha/deplasman model örneği, iki taraf için 20 son maç kimliği |
| Input SHA-256 | dd5459142f62f24e3c847cee367ac34a69bae64b5125af9f6102e6496f6663e2 |
| Geri okunan nesne SHA-256 | ba1a986d39cb3895d17c934f65855c95ac378037f2b8a6f43c1920036db878d2 |
| Kalibrasyon | MODEL_NOT_CALIBRATED |

Nesne anahtarı biçimi season, league, date, match, model ve source bileşenlerini içerir. Tam örnek ve makbuz kuru çalışma raporunun example ve receipts alanlarında yer alır. OpenLigaDB gözlem zamanı gerçek GET sonrasındaki sistem saatidir. Kaynak sürümü, sağlayıcının ilgili maç kaydı için kanonik içeriğin SHA-256 özetiyle temsil edilir. [Fikstür kaynağı](https://api.openligadb.de/getmatchdata/bl1/2026) · [OpenLigaDB lisansı](https://openligadb.de/en/license)

## Veri akışı

1. Mevcut günlük tahmin worker’ı doğrulanmış günlük fikstürü ve lig başına bir ortak geçmiş indeksini kullanır. Kimlik, saat, onaylı kaynak, lisans ve gözlem zamanı doğrulanır. UTC başlama zamanı, İstanbul maç tarihi ve kaynak kimliği tutarlılığı koşuldur.
2. Snapshot, veri kesiminden önce görülen eğitim skorlarını, arşiv makbuzlarını, son 5/10/20 maç kimliklerini, iç saha/deplasman özetlerini ve veri yeterliliğini dondurur. Aynı girdi ilk kaydı yeniden kullanır. Model, maç kimliği, kaynak içeriği veya girdi hash’i değişirse anahtar değişir. Koşullu PUT ve SHA-256 geri okuma, üstüne yazmayı ve içerik çelişkisini engeller. Nesnenin arşiv zamanı depolama sağlayıcısının metadata’sından okunur. Maç başladıktan sonra yazılmış kayıt holdout veya tahmin makbuzu sayılmaz.
3. Daha sonraki sonuç çalıştırması, önceden kaydedilmiş snapshot’ı aynı maç kimliği, takım sırası ve başlama saati ile eşler. Sağlayıcının bitmiş maç skoru, bağımsız onaylı R2 sonuç kaydıyla eşleşmelidir. İki sonuç gözlemi de maç başladıktan sonra gerçekleşmelidir. Kalibrasyon tekrar okuması sonucunun R2 makbuzunu yeniden doğrular.
4. Kalibrasyon, aynı ligin izinli sezonlarındaki dondurulmuş maçları kronolojik 60/40 ayırır. Holdout maçlarının skorları birbirinin eğitim girdisine girmez. Model mevcut frekans taban çizgisine karşı Brier, log-loss ve kalibrasyon hatasını pazar bazında ölçer. Eşikler en az 80 holdout, her sonuç sınıfı için en az 12, kalibrasyon hatası en fazla 0,08 ve iki baseline kapısıdır. Bugünkü gerçek holdout boş olduğu için 1/X/2, 2,5 Alt/Üst ve KG için bu metrikler hesaplanamadı.
5. Kart okuma yolu mevcut günlük tahmin anahtarını kullanır. Yeni kayıt varsa snapshot SHA-256’sını ve model çıktısını doğrular. Yakın zamanda değişen kaynak revizyonuyla uyuşmayan kayıt kullanılmaz. Kalibre edilmiş önizleme, gerekli veri ve maç önü kanıtı varsa gösterilir. Gerçek yayın için mevcut PostgreSQL ledger makbuzu ve işlem zamanı gerekir. Groq metni kanıt listesindeki doğrulanmış ifadelerden gelir. Skor kendi alanında kalır.

PostgreSQL aktif maçlar, günlük iş günlüğü ve yayın ledger’ı için kullanılır. Kalıcı geçmiş, kanıt ve sonuç makbuzları R2 kapsamındadır. Mevcut kontrollü ledger şeması yeterli. 48 saatlik retention kapsamı mevcut operasyonel tablolarla sınırlı ve iki silme kapısı kapalı. Kuru çalışma SQL ve Groq kullanmaz. Kalıcı yazıcı anahtar ve içerik SHA-256’sına bağlı ayrı onay gerektirir. Mevcut CLI ve yalnız workflow_dispatch olan GitHub işi bellek hedefiyle sınırlıdır.

## Performans

Aynı 25 maç ve Ligue 1 için 9/9 önizleme korundu. Üç karşılaştırmalı örnekte bülten ilk istekte 96 R2 okuması yaptı. Medyan 3,46 sn, en yakın sıra p95 4,56 sn ve sıcak medyan 16,2 ms ile 0 R2 okuması ölçüldü. #130 karşılıkları 96, 6,74 sn, 9,35 sn ve 26 ms idi. Bu örnekte ağ süresi değişkendi. Bültenin betimleyici fallback’i artık arşiv holdout’u yeniden hesaplamıyor. Yeni kanıt R2 okumaları yalnız bağlı bir tahmin snapshot’ı bulunduğunda yapılır.

## Çalıştırma ve yayın

Backend dizininden, mevcut DAILY_ANALYSIS_READ_R2_* salt okunur ayarlarıyla:

    python -m app.jobs.daily_prediction_worker --dry-run --prematch --day 2026-12-05 --league all --max-matches 25 --max-r2-reads 1000 --max-groq-calls 0 --repeat --report prematch-report.json

Bir sonuç çalışmasını denemek için ilgili geçmiş tarihi ve --settle seçeneğini kullanın. GitHub manuel workflow çalıştırması ve üretim ortamında kalıcı PUT, migration, retention ve yayın devreye alma kontrolleri NOT_RUN. PostgreSQL sözleşmesi izole CI veritabanındaki geçici ledger üzerinde test edilir.

**Üretim kararı · NO-GO.** Salt okunur toplama ve snapshot geri okuması taslak incelemeye hazır. Kalıcı arşiv yazımı ve yayın ayrı onay gerektiriyor. Gerçek tahmin için ayrıca yeterli maç önü holdout ve doğrulanmış sonuç kanıtı birikmeli.
