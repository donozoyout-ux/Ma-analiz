# Günlük maç analizi ve retention denetimi

Bu değişikliğin tabanı `codex/render-single-service` dalındaki `d086ba0de0d17b15712fe2d2f1233b02cfe1ac49` commit’idir. Bülten bağlantılarını getiren [PR #119](https://github.com/donozoyout-ux/Ma-analiz/pull/119) ve 30 saniyelik doğrulanmış sezon önbelleği bu tabanda bulunur.

## Fikstür ve analiz girdileri

Worker, İstanbul takvim gününe ait bültenle aynı R2 günlük manifestlerini okur. Fikstür ve geçmiş kayıtlar için onaylı OpenFootball commit’i, kaynak ve lisans adresi, kaynak dosyası hash’i, manifest ve Parquet SHA-256 değerleri, R2 boyut ve hash metadata’sı, satır sayısı ve maç kimlikleri kontrol edilir. Arşiv gözlem zamanı maç gününün İstanbul saatiyle 00.00 sınırına ulaşmış skorlar hesaplamaya girmez. Fikstür makbuzu ayrı tutulur. Skorların statüsü **kaynak bildirimi** olarak kalır. Bağımsız resmî FINAL doğrulaması retention için ayrı bir koşuldur.

`de.bl1`, `en.pl`, `es.1`, `it.1`, `fr.1`, `be.1` ve `tr.1` kapsam tanımlarına sahiptir. Süper Lig’in 2026–27 ve 2027–28 sezonları kaynak lisansı nedeniyle kapalıdır. Diğer liglerin 2027–28 verisi onaylı kaynak bekler. Arşivlenmemiş günler ve eski toplu arşivde yer alıp günlük lisans makbuzu olmayan fikstürler yayın adayına dönüşmez. Bülten bağlantısında mevcut doğrulanmış sezon karşılaştırmasına başvurulabilir. OpenLigaDB bülteni bağlantısının çalışması, lig, tarih ve takım adlarının doğrulanmış arşivde eşleşmesine bağlıdır.

Gelişmiş betimleyici analiz motoru son 5, 10 ve 20 maçın kapsamını bağımsız hesaplar. Veri eksikliğinde ilgili pencere yalnız örnek sayısını gösterir. Yetersiz örneklemde maç değerlendirmesi üretilmez. Worker, ayrı salt okunur SQL bağlantısı sağlandığında teknik metrikleri de hesaplar. Kalıcı snapshot’a yalnız `statistics` ve `analysis_snapshots` için aynı açık kullanım izni bulunan, doğrulanmış gözlemler ve bunların hash makbuzları girer. Eksik korner ve kart değerleri `null` kalır. API, izinli canlı SQL verisiyle boş teknik alanları zenginleştirebilir. Kaynağa ait oran toplama akışı kullanılmaz.

## Snapshot anahtarı ve okuma yolu

```text
analysis-snapshots/v2/season=<season>/league=<league>/date=<YYYY-MM-DD>/match=<pair-sha256>/model=advanced-descriptive-v1/source=<input-sha256>.json
```

Takım çifti hash’i normalleştirilmiş ev ve deplasman adlarını kullanır. Maç ve takım kimlikleri içerikte saklanır. Girdi hash’i, seçilen fikstür ve geçmiş veri makbuzlarından üretilir. R2 nesne metadata’sındaki içerik SHA-256 değeri ve boyut geri okumada kontrol edilir. R2 nesnesinin oluşturulma zamanı API’ye yansıtılır. İlk yazım koşullu oluşturmadır. Aynı anahtar ve aynı gövde tekrar kullanılır. Aynı anahtarda farklı içerik çelişki olarak reddedilir. Yeni model veya değişen kaynak makbuzu ayrı anahtar üretir.

`GET /api/v1/analysis/v3/daily-match` yalnız ilgili maç ve model önekine bakar. En fazla 32 revizyon listelenir. En yeni doğrulanabilir adayın maç kimliği ve hash’i kontrol edilir. Çelişki, bozuk kayıt, eşit yayın zamanı veya R2 hatasında mevcut doğrulanmış sezon okuması üzerinden hesaplama denenir. Bu okuma da başarısızsa API hata döndürür. Hazır kayıt için ve mevcut sezon okumaları için ayrı 30 saniyelik, süreç içi üretim önbellekleri kullanılır. Bülten bağlantısında takım kataloğu ancak kullanıcı açtığında yüklenir. API loglarında snapshot ve sezon önbellek durumu, R2 istek sayısı, hesaplama süresi ve toplam süre bulunur.

`match_analyses` mevcut operasyonel analiz çıktılarının tablosudur. `active_matches.id` alanına cascade silmeli yabancı anahtar taşır. Tarih ve model sürümü içeren benzersizliği R2 snapshot kimliği olarak kullanılmaz. Yeni indeks, tablo veya migration gerekmez.

## Çalıştırılabilir dry-run

```sh
cd backend
python -m app.jobs.daily_analysis_worker --dry-run --day 2026-12-03 --max-matches 100 --report daily-analysis-report.json
python -m app.jobs.retention_validation --daily-analysis-plan --effective-hours 32 --output retention-plan.json
```

Worker’ın canlı kaynak okuması için komuta `--read-r2` eklenir. `DAILY_ANALYSIS_READ_` öneki altında `R2_ENDPOINT`, `R2_BUCKET`, `R2_ACCESS_KEY_ID` ve `R2_SECRET_ACCESS_KEY` gerekir. Teknik metrikler için isteğe bağlı `DAILY_ANALYSIS_READ_DATABASE_URL` ayrı salt okunur PostgreSQL erişimi sağlar. GitHub workflow’u yalnız `workflow_dispatch` çalıştırır. İlk adım sentetik girdiyle InMemoryObjectStore makbuzunu ve tekrar koşusunu üretir. `read_r2` varsayılanı kapalıdır. Canlı dry-run da yalnız LIST/HEAD/GET yapar ve tüm aday kayıtları bellekte doğrular. En fazla 100 maç, 20.000 kaynak çağrısı, tek listede 1.000 nesne ve toplam 128 MiB kaynak okuması uygulanır. Eksik, engelli, kısmi veya limitli liglerin durumu JSON raporunda ayrıntılanır.

İleride yayına alınabilecek çağrı, ayrı yayın kapısı ve bağımsız onaylanan `publication_plan_sha256` ile aynı günün girdilerini yeniden okuyup hesaplar. Planın tamamı eşleşince ilgili anahtarlarla sınırlı koşullu PUT ve geri okuma yapılır. Kısmi hata sonrasında aynı plan aynı anahtarlarla devam eder. Bu çağrı için üretimde ayrı yazma yetkisi, gerçek readback kanıtı ve işletim onayı gerekir. Yeni workflow GitHub varsayılan dalında bulunana kadar GitHub Actions manuel tetiklemeyi sunmayabilir.

## PostgreSQL denetimi

Release dalındaki uygulama varsayılanı ve retention scheduler 48 saattir. `main` üzerindeki etkin GitHub scheduler 32 saati açıkça ayarlar. [3 Aralık 2026 TSİ otomatik koşusu](https://github.com/donozoyout-ux/Ma-analiz/actions/runs/46999975238) 32 saati raporladı ve silme gerçekleştirmedi. 48 saat inceleme hedefi olarak kalır. `--effective-hours` ile doğrulanmış çalışma ayarı verilir. Parametre sağlanmazsa etkin politika belirsiz sayılır. Üretimde hangi veri sınıfının hangi iş tarafından tutulduğu ayrıca doğrulanmalıdır. Yeni komut, ayrı `DAILY_RETENTION_READ_` önekli SQL bağlantısı ve R2 kimlik bilgilerini kullanır. PostgreSQL işlemi salt okunur ve repeatable read’dir. Plan, sınırlı bir sayfada mevcut Parquet ve ledger makbuzlarını, aynı history API’nin geri okumasını, FINAL skor ve kaynak kimliğini, 48 saat eşiğini, desteklenen maçlarda R2 analiz kaydını ve onay eksikliğini raporlar. Sağlayıcılar arası eşleşme için doğrulanmış kimlik kaydı gerekir. Çıktıdaki eylem `KEEP` olur. Temizlik kapsamı onaylanana ve uçtan uca arşiv kanıtlanana kadar iki silme kapısı kapalı kalır.

Kalıcı koruma kapsamı `users`, `system_settings` (kaynak kimliği, lisans, import ve audit makbuzları dahil), `bookmakers`, `job_runs`, `archive_jobs`, `historical_ingest_days`, `daily_metrics`, `lessons` ve `notification_deliveries` tablolarını içerir. Model yayın makbuzları ve tahmin ledger’ları da sistem kanıtıdır. Operasyonel maçlar, sonuçlar, oranlar, teknik istatistikler, analizler, tahminler ve kuponlar mevcut lifecycle taramasında yalnız arşiv kanıtıyla değerlendirilir.

## Üretim kararı

**Dry-run GO. Otomatik üretim yayını ve PostgreSQL temizliği NO-GO.** Canlı dry-run için ayrı salt okunur kimlik bilgileri, kaynakların günlük yayın ve gözlem kanıtı, operasyonun onayladığı yayın planı, teknik veri için yeniden kullanım izni ve doğrulanmış kimlik eşlemesi gerekir. 3 Aralık 2026 TSİ denetiminde [retention scheduler](https://github.com/donozoyout-ux/Ma-analiz/actions/runs/47113724766/job/144279557086) 9 doğrulanmamış sonuç nedeniyle arşiv aşamasında durdu. [Watchdog](https://github.com/donozoyout-ux/Ma-analiz/actions/runs/46980096533/job/143818433893) güncel R2 geri okuma kanıtı bulamadı ve `STORAGE_RECONCILE_REQUIRED` bildirdi. `AUTO_RETENTION_DELETE_ENABLED` ve `OPERATIONAL_DELETE_ENABLED` kapıları bu değişiklikle açılmaz.
