# V6 günlük veri hattı teslim raporu

Bu rapor PR #150’nin finalizasyonuna aittir. Çalışma dalı `codex/v6-daily-data-pipeline`. Üretim testi salt okunur, PostgreSQL ve günlük arşiv yazma testleri izolasyonludur.

## Bağımsız final kaynağı

| Lig | İzinli adayın doğrulanmış son skor günü | Günlük final kararı |
| --- | --- | --- |
| Süper Lig | OpenFootball Türkiye dosyasında 7 Eylül 2026. Mevcut 2026–27 Süper Lig kaynak politikası lisans engelini koruyor. | NO_GO |
| La Liga | OpenFootball JSON, 20 Eylül 2026. 64 açık FT kaydı. | NO_GO |
| Serie A | OpenFootball JSON, 20 Eylül 2026. 50 açık FT kaydı. | NO_GO |
| Ligue 1 | OpenFootball JSON, 20 Eylül 2026. 41 açık FT kaydı. | NO_GO |
| Belçika Pro League | OpenFootball Belgium, 7 Ağustos 2026. 1 açık FT kaydı. | NO_GO |
| Portekiz Primeira Liga | OpenFootball JSON, 20 Eylül 2026. 58 açık FT kaydı. | NO_GO |
| İskoçya Premiership | OpenFootball Europe, 20 Eylül 2026. 42 açık FT kaydı. | NO_GO |

Altı CC0 dosyası revizyon ve SHA-256 ile eşleştirildi ve doğrulayıcıya eklendi. Kayıt, o tarihte var olan bir Bzzoiro finalini tekil lig, sezon, yerel takvim günü ve yönlü takım kimliğiyle teyit edebilir. Kaynak saat dilimi belirtmediğinde yapay başlangıç saati oluşturulmaz. Kaynak günü ve İstanbul günü eşleşmelidir. Düz `[0,0]` yer tutucuları atlanır. Aday penceresi son FT tarihinden sonra başlıyorsa `FINAL_SOURCE_STALE` kaydedilir. Her sabit dosyanın son üç günlük skor penceresi canlı Bzzoiro ile karşılaştırıldı. La Liga 9, Serie A 10, Ligue 1 9, Portekiz 8, Belçika 1 ve İskoçya 6 olmak üzere 43/43 skor eşleşti. Güncel skor olana kadar bu altı adaptör günlük final kapsamını artırmaz. Aynı sigorta gelecekteki revizyonlar için kod incelemesiyle geçerlidir. [OpenFootball JSON lisansı](https://github.com/openfootball/football.json/blob/3b8066e9c5825a84536185b8f11482cee3c7cb97/LICENSE.md) · [OpenFootball Europe](https://github.com/openfootball/europe) · [OpenFootball Belgium](https://github.com/openfootball/belgium)

Football-data.org ücretsiz kapsamı La Liga, Serie A, Ligue 1 ve Primeira Liga’yı listeliyor. Belçika ve İskoçya ücretsiz listede yok. Ayrı API anahtarı ve kalıcı arşiv kullanımı için açık proje izni doğrulanamadı. Goaloo ve Football-Data.co.uk için önceki günlük arşiv kısıtları sürüyor. Bzzoiro başka bir Bzzoiro ucu üzerinden ikinci kanıt sayılmaz. Bundesliga, Premier League, Eredivisie ile Şampiyonlar Ligi, Avrupa Ligi ve Konferans Ligi için Bzzoiro ve OpenLigaDB eşleşmiş maç bazında doğrulamaya devam edebilir. [Football-data.org kapsamı](https://www.football-data.org/coverage) · [Atıf koşulları](https://www.football-data.org/documentation/faq) · [Depo kaynak politikası](../backend/app/providers/source_policy.py)

## Bzzoiro V2 canlı teknik kapsam

14 Kasım–11 Aralık 2026 aralığından her öncelikli lig için altı bitmiş maç seçildi. Maçın iki tarafında da sayısal değer olan pazarlar sayıldı. Hakem adı ilgili hakem ucundan çözüldü. İstekler salt okunur ve toplam 163 çağrıyla tamamlandı.

| Alan | Gözlenen / örnek | Oran |
| --- | ---: | ---: |
| 90 dakika gol skoru | 78/78 | %100 |
| Ev/deplasman korneri | 78/78 | %100 |
| Ev/deplasman ilk yarı korneri | 78/78 | %100 |
| Ev/deplasman sarı kartı | 78/78 | %100 |
| Ev/deplasman kırmızı kartı | 78/78 | %100 |
| Hakem adı | 72/78 | %92,3 |

İskoçya Premiership hakem adı 0/6, diğer 12 lig 6/6. Örnek sonuçları tarih aralığı ve lig başına altı maçla sınırlı. [Denetim komutu](../backend/scripts/audit_v6_bzzoiro_coverage.py) · [Bzzoiro istatistik sözleşmesi](https://sports.bzzoiro.com/docs/football/events/)

## Modül kararları

| Modül | Karar | Kanıt veya sınır |
| --- | --- | --- |
| Fikstür toplama | GO | 19 canlı çağrı, 200 gözlem. Doğrulanmış finalden bağımsız kayıt paketi. |
| PostgreSQL aktif maç kaydı | GO, izolasyonda | Paket tek işlemde uygulandı ve 141 tekil maç verdi. Yeniden uygulamada 0 paket. Gerçek migration için aşağıdaki değişiklik prosedürü geçerli. |
| Maç öncesi tahmin | GO, deneysel | PostgreSQL gerçek saat ve değişmezlik kuralları korunuyor. Model yayını NO_GO. |
| Final doğrulama | GO, altı mevcut çift kaynaklı ligde | Eşleşme bazında iki kaynak zorunlu. Tablodaki yedi ligin güncel finalleri NO_GO ve fikstür kapısı ayrı. |
| R2 arşivleme ve okuyucu uyumluluğu | GO, izolasyonda | Üretimden salt okunur 60.293 temel satır ve izole S3 uyumlu uçta bir yeni günlük manifest. Aynı V6 okuyucusunda 60.294 satır döndü. |
| Render Free okuyucu aktivasyonu | NO_GO | 0,1 CPU’da 460 saniyelik denemede hazır arşiv yanıtı yok. 0,15 CPU’da soğuk arşiv 327,8 saniye. |
| Tahmin performansı | GO, deneysel | 7/30/90 günlük pencereler bağımsız PostgreSQL görevi. Arşiv erişimi gerekmez. |
| Zamanlama | GO, kapalı şablon | Üretim aktivasyonu yapılmadı. |
| Dokuz yerel tahminin kalıcı aktarımı | GO, doğrulanmış plan | Gerçek aktarım yapılmadı. |

## Render Free okuyucu deneyi

Docker Linux ortamında mevcut tek servis imajı, bağlı güncel backend, Next.js ve FastAPI aynı cgroup altında. Üretim R2 salt okunur. Arşiv okuma kapısı test sürecinde açık. Soğuk süre ilk `/health/live` başarısından ilk hazır `/api/v1/v6-preview` yanıtına kadar. Sıcak süreler on ardışık API isteği. RAM Linux cgroup `memory.current` ve `memory.peak`, CPU `cpu.stat` üzerinden. Canlı Render hizmetindeki yük ve bugünkü sıfır günlük manifestten daha büyük R2 öneki farklılık gösterebilir. [Ölçüm komutu](../backend/scripts/benchmark_v6_reader.py) · [Render Free sınırları](https://render.com/docs/compute-plans)

| Linux cgroup limiti | Soğuk arşiv | CPU zamanı | Tepe RAM | Sıcak API medyan / en yüksek |
| --- | ---: | ---: | ---: | ---: |
| 512 MiB / 0,1 CPU | 460 s sınırında hâlâ HTTP 202 | 45,90 CPU-s | 309,3 MiB | 0,301 s / 0,396 s (ayrı kontrol) |
| 512 MiB / 0,15 CPU | 327,80 s, HTTP 200, 60.293 satır | 51,05 CPU-s | 319,2 MiB | 0,300 s / 0,507 s |

0,15 CPU çalışmasında liveness 21,70 saniye. 0,1 CPU çalışmasında toplam süre 461,60 saniye ve arşiv henüz tamamlanmamıştı. Ayrı sıcak kontrolde aynı işlem 1 CPU ile 45,22 saniyede arşivi hazırladı, sonra cgroup 0,1 CPU’ya indirildi. On sıcak istekte toplam 0,324 CPU-s ve 314,2 MiB tepe RAM ölçüldü. İkinci arşiv önbelleği kullanılmadı. Tepe RAM, boş günlük önek senaryosu dahil cgroup’daki iki web sürecini de kapsar.

## GitHub Actions maliyeti ve zamanlama

Hazırlanan şablon `Europe/Istanbul` kullanır. 06:00 ve 09:00 toplama, 06:05 ve 09:05 bağımsız aktif kayıt, 10:25–02:55 arasında yarım saatte bir tahmin ve final, 03:00 arşiv ve performans. 39 tetikleme/gün, 30 günde yaklaşık 1.170 çalışma. Çalışma başına 3–7 dakika varsayımıyla yaklaşık 3.510–8.190 runner dakikası/ay. Kamuya açık repoda standart `ubuntu-latest` runner için **0 USD/ay** hesaplama maliyeti. Özel repoya geçilirse GitHub Free kotası 2.000 dk/ay. Aynı varsayım ve 0,006 USD/dk ile kota üzeri yaklaşık 9,06–37,14 USD/ay. Tahmin depolama, R2 ve PostgreSQL faturalarını içermez. [GitHub faturalama](https://docs.github.com/en/billing/concepts/product-billing/github-actions) · [Actions limitleri](https://docs.github.com/en/actions/reference/limits)

GitHub, zamanlanan işleri default branch’ten başlatır ve yoğunlukta geciktirebilir. Zamanlama periyodu 5 dakikanın altına inemez. Standart hosted işinin platform sınırı 6 saat, repo şablonunda sınır 15 dakika. PostgreSQL kilidi ve kalıcı batch sayesinde bir tetikleme kaçarsa sonraki aktif kayıt işi bekleyen paketi uygular. Bir sonraki yarım saat çalışması da aktif paketleri kontrol eder. Şablon `docs/` altında kapalı. [Zamanlama sözdizimi](https://docs.github.com/en/actions/reference/workflows-and-actions/workflow-syntax#onschedule) · [Kapalı şablon](v6-daily-worker.yml.example)

## PostgreSQL migration ve geri dönüş

1. **Ön kontrol.** Üretim onayı alındıktan sonra yedek ve noktaya dönüş imkânını doğrulayın. Salt okunur bağlantıyla hedef DB ve şema kimliğini, mevcut Alembic başını ve altı V6 tablosundan hangilerinin bulunduğunu kaydedin. İzole veritabanında aynı DDL’yi ve izinleri prova edin.
2. **Şema kurulumu.** `backend/` altında `V6_DAILY_DATABASE_URL` yalnız onaylı hedefi gösterecek şekilde `python -m migrations.controlled.v6_daily --apply`. Advisory lock ve tek PostgreSQL işlemi sıfırdan kurulum veya önceki V6 şemasına `v6_daily_fixture_batches` ekleme yapar. Eksik ya da beklenmeyen kısmi şema hatada kapanır. Genel Alembic başı değişmez. İkinci çalıştırmada `ALREADY_INSTALLED`.
3. **Roller.** Web rolüne yeni tablolar için `SELECT`. İşlemci rolüne gerekli okuma, ekleme ve güncelleme ile identity sequence izinleri. Tahmin ve değerlendirme tabloları için salt okumaya ek olarak `INSERT` yeterli. Bu rollere tablo sahipliği, DDL, DELETE veya TRUNCATE vermeyin. İşlemcinin çalıştığı bağlantının search path’ini hedef şemaya sabitleyin.
4. **Kademeli açılış.** Başta tüm V6 yayın ve arşiv kapıları kapalı. Kayıt sayısı, batch ack, geçmiş kayıt reddi, salt okunur API ve R2 makbuzu izole doğrulamada geçtiğinde her modül için ayrı onay kullanın. Önce fikstür. Final ve günlük okuyucu kendi kapılarına tabi.
5. **Geri dönüş.** İş tetiklerini ve tüketicileri durdurup `V6_DAILY_READ_ENABLED`, `V6_DAILY_FINAL_READ_ENABLED`, `V6_DAILY_ARCHIVE_READ_ENABLED` ve `V6_DAILY_R2_WRITE` değerlerini kapatın. Gerekirse işlemci ve web V6 izinlerini geri alın ve önceki uygulama commit’ine dönün. Şema, R2 makbuzları, tahminler ve değerlendirmeler korunur. DDL işlem içinde hata verirse PostgreSQL otomatik rollback yapar.

## Dokuz yerel tahminin kalıcı aktarım planı

Salt okunur komut `PYTHONPATH=. python scripts/plan_v6_legacy_predictions.py --root .local/v6-final/prediction-ledger` (`backend/` içinden ve gerçek yerel defter yolu ile). Dokuz benzersiz dosya, 27.058 bayt, altı pazarın her birinde dokuz kayıt ve sıfır tamamlanmış değerlendirme doğrulandı. Manifest SHA-256 `7052f17338f1e14d389ebc19f86e808e58290cbd16aa9adebf68a82531bb817f`.

1. Mevcut dokuz dosyayı olduğu gibi alın. Salt okunur plandaki dosya ve defter payload SHA-256 değerleri, zaman damgası dizeleri, fikstür kimliği ve orijinal `captured_at`/`kickoff` korunur.
2. Ayrı onayla, erişimi kısıtlı R2’de `daily/v6-legacy-predictions/<manifest-sha256>/predictions/<dosya>` altına koşullu PUT. Dokuz dosyayı GET yapıp bayt ve SHA-256 ile doğruladıktan sonra değişmez manifesti son adımda koşullu yazın ve geri okuyun. İkinci çalıştırma aynı makbuzları doğrular. Aktarım zamanını manifestin dışında ayrı bir makbuza kaydedin.
3. Bu tarihsel kaynak iddiaları `LOCAL_CLOCK_SOURCE_REPORTED` ve `publishable=false` olarak saklanır. Canlı tahmin tablosuna geri tarihli INSERT veya trigger değişikliği yapılmaz. Sonraki ayrı bir çevrimdışı araştırma değerlendirmesi için orijinal kimlik, yönlü takımlar, başlangıç ve doğrulanmış final bağı kanıtlanırsa ayrı değerlendirme makbuzu kullanılabilir. Mevcut performans veri kümesine otomatik katılmaz.
4. Aktarım kontrolünden geçene kadar yerel dosyalar kaynak kayıt olarak kalır. İptal halinde tüketici ve yazma izni kapatılır, doğrulanmış kopyalar korunur.
