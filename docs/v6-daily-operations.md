# V6 günlük işlemci

## Kaynak ve kapsam

12 Aralık 2026’da Bzzoiro V1 olay adresi 410, V2 olay ve lig adresleri 200 yanıtladı. V2 kataloğu öncelikli 13 müsabakayı içeriyor. Eski homepage bültenindeki dört OpenLigaDB müsabakası ve yalnız onaylı sabit arşiv dilimlerini kullanan günlük fikstür kodu daha dar kapsam sunuyor. Yeni işlemci Bzzoiro V2 ve mevcut OpenLigaDB sezon uçlarıyla İstanbul’da bugün dahil sekiz günü toplar. [Bzzoiro etkinlik API’si](https://sports.bzzoiro.com/docs/football/events/) · [OpenLigaDB API](https://api.openligadb.de/index.html)

OpenLigaDB bağımsız karşılaştırma ligleri Bundesliga, Premier League, Eredivisie ve üç UEFA kupası. Bu kaynak toplum katkılıdır ve lig ya da hafta kapsamı eksik olabilir. Altı OpenFootball CC0 kaynağı hash ve revizyonla sabitlenmiştir. Güncel pencereden eski final kayıtları kapsam dışı tutulur. [Finalizasyon raporu](v6-daily-finalization.md). Süper Lig güncel OpenFootball kaynağı repo politikasında lisans bekliyor. Goaloo ve Football-Data.co.uk için mevcut depo politikası bu günlük arşive izin vermiyor. Gerekli ikinci kaynak bulunmayan yedi ligde fikstür gösterilebilir ve final doğrulaması bekler. Kupa uzatma veya penaltı maçı için açık 90 dakika kanıtı bulunmadığında da final bekler. [OpenLigaDB lisansı](https://openligadb.de/en/license) · [Mevcut kaynak politikası](../backend/app/providers/source_policy.py)

Bzzoiro 4.0 koşulları kurum içi saklama ve uygulama içinde göstermeye izin verir. Ham verinin toplu yeniden dağıtımına izin vermez. İşlemci açık `V6_DAILY_BZZOIRO_ALLOWED=1` ayarı ve token ile erişir. `V6_DAILY_ODDS_ALLOWED=1` varsa konsensüs oranları ve gözlenen Asya handikabı çiftleri iç arşive alınır. OpenLigaDB için ODbL atfını koruyun ve veri tabanı dağıtımı gerekiyorsa kaynak lisansının paylaşım şartlarını inceleyin. [Bzzoiro lisans koşulları](https://sports.bzzoiro.com/docs/api-license/) · [OpenLigaDB kullanım koşulları](https://openligadb.de/en/terms-of-use)

## Kurulum ve işler

`backend/` içinden izole veya açıkça onaylı PostgreSQL için `V6_DAILY_DATABASE_URL` ile `python -m migrations.controlled.v6_daily --apply`. Kurulum mevcut veritabanı tablolarından bağımsızdır ve ikinci çağrıda şemayı doğrular. Web `DATABASE_URL` üzerinden aynı şemayı okuyacaksa açık `V6_DAILY_READ_ENABLED=1` gerekir. İşlemci için gerekli olan yazma yetkileri yalnız yeni V6 tablolarına verilebilir. Üretim işini şema sahibinden ayrı, TRUNCATE ve DDL yetkileri olmayan rol ile çalıştırın.

| İstanbul saati | Komutun son argümanı | Kapsam |
| --- | --- | --- |
| 06:00 | `fixtures` | Bugün ve sonraki 7 gün |
| 09:00 | `fixture-recheck` | Aynı aralıkta eksiklerin kontrolü |
| 06:05 ve 09:05 | `active-matches` | Kaydedilmiş paketlerden PostgreSQL aktif maç kaydı |
| 10:25–02:55, yarım saatte bir | `prematch`, `results` | Önümüzdeki iki saatteki uygun fikstür ve son üç İstanbul gününde final gözlemleri |
| 03:00 | `archive`, `performance`, `retention-dry-run` | Parquet, 7/30/90 gün performansı, 32 saatlik temizlik adayları |

Komut `python -m app.jobs.v6_daily_worker <iş>`. PostgreSQL advisory lock tüm V6 işlerini seri çalıştırır. İş başlangıcı ve sonucu kalıcıdır. Sonraki kilit sahibi yarım kalan kaydı `INTERRUPTED` olarak işaretler. İşlemci Bzzoiro kota başlığını izler, sıfır kota veya 429 sonrası aynı kaynağa erişimi durdurur, çalışma başına 180 çağrıyla sınırlıdır ve geçici Bzzoiro ağ veya 5xx hatasında bir kez dener. OpenLigaDB sezon başına bir istek ve ardışık kaynak işleri arasında 15 dakika bekleme uygular. Örnek iş akışı çağrıları dört dakika, tüm GitHub işi 15 dakika ile sınırlar. [Bzzoiro kota sözleşmesi](https://sports.bzzoiro.com/docs/conventions/)

Standart GitHub-hosted runner kamuya açık repo için mevcut ücretsiz seçenek. [Hazırlanan zamanlama](v6-daily-worker.yml.example) GitHub’ın çalıştırmadığı konumda tutulur. İleride aktivasyon için default branch üzerinde iş akışı, dağıtım ortamı ve `V6_DAILY_AUTOMATION_ENABLED=1` ayrı onay ister. Zamanlama gecikirse PostgreSQL gerçek saat kontrolü geçmiş tahmini reddeder. Render web süreci yalnız API ve mevcut isteğe bağlı arşiv okuyucusunu çalıştırır. [GitHub zamanlama davranışı](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#schedule)

## Arşiv ve saklama

İşlemci `V6_DAILY_R2_ENDPOINT`, `V6_DAILY_R2_BUCKET` ve `V6_DAILY_R2_ACCESS_KEY_ID`/`V6_DAILY_R2_SECRET_ACCESS_KEY` kullanır. Yazma için `V6_DAILY_R2_WRITE=1` gerekir. Üretim okuyucusuyla aynı bucket daha sonra onaylandığında mevcut bucket adı kullanılır. Üretim anahtarıyla ad alanı `daily/v6/` olarak sınırlandırılmalıdır. Her doğrulanmış maç `league/season/date/<mac-id>/` altında SHA-256 isimli Parquet ve koşullu `manifest.json` oluşturur. Günlük bölümde birden çok değişmez dosya olabilir. Manifest bir satırı, kaynak/lisans bilgisini, veri kapsamını ve arşiv zamanını içerir. Manifest eksikse okuyucu Parquet’i atlar. PostgreSQL’deki makbuz Parquet ve manifestin SHA-256 değerlerini taşır. Arşiv girdisi yarım kalan yükleme boyunca sabit kalır. `fixtures` ve `fixture-recheck` önce kalıcı giriş paketi oluşturur. `active-matches` kaydı ve paket onayını atomik işler. Final işi yalnız kayıtlı maçlara final işleyebilir.

Mevcut üretim okuyucusu `V6_DAILY_ARCHIVE_READ_ENABLED=1` ile aynı bucket’taki günlük manifestleri de okuyabilir. Başlangıç ve sonraki saatlik istekle yenileme mevcut tek snapshot yükleyicisinden yapılır. Eski birleşik arşivdeki kayıt günlük arşivle çelişirse eski kayıt korunur. Günlük önek için 5.000 manifest işlem sınırı var. Canlı okuyucuda açmadan önce Render bellek ve yükleme süresinin doğrulanması gerekir. `staging/v6-cc0` veya mevcut tarihsel öneklere bu işten yazma yolu yoktur.

Eski kodun genel `operational_retention_hours` varsayılanı 48 saattir. V6 planı kullanıcının verdiği 32 saati **doğrulanmış final kaydının** zamanına uygular. Silme adaylığı için final doğrulaması, açık karantina bulunmaması, başarılı arşiv, yeniden gerçek GET, eşleşen SHA-256 ve satır sayısı ile gözlenen pazarlardaki tahmin sonuçlarının defterde bulunması gerekir. Final bildiren Bzzoiro maçlarının teknik alanları doğrulama beklerken de iç tabloda toplanır. Doğrulama olmadan arşivlenmez veya puanlanmaz. Eksik teknik alanlar null kalır ve puanlanmaz. `AUTO_RETENTION_DELETE_ENABLED=false` ve `OPERATIONAL_DELETE_ENABLED=false`. V6 planı sadece aday ve bekletme nedeni üretir. Tahmin ve değerlendirme tabloları aktif maç kaydından bağımsız kalır. Dokuz mevcut yerel tahmin bu değişiklikten önce hash ile doğrulandı ve kaynak dosyalarında kaldı.

## Yayın durumu

Tarih kesimli yerel modellerin sonuçları deneysel. İç defter her tahminde gerçek PostgreSQL saatini, model ve veri hash’ini ve maç başlangıcını kaydeder. Pazar değerlendirmesi bağımsız skor teyidinden sonra başlar. Brier 1X2’de üç sınıfın hatalarının toplamı, ikili pazarlarda pozitif sınıfın karesel hatasıdır. Log Loss doğal logaritmayla hesaplanır.
