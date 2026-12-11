# MA-ANALİZ V3.8 üretim denetimi ve yayın kararı

Denetim günü **1 Aralık 2026**, saat dilimi **Europe/Istanbul**. Kanıtlar Render deployment kaydı, Render PostgreSQL salt okunur transaction, R2 LIST/HEAD/GET, GitHub Actions logları, üretim API GET çağrıları ve izole V3.7 testlerinden geliyor. [Makine okunur rapor](v38-production-readiness.json)

| Soru | Sonuç |
| --- | --- |
| Render şu anda hangi commit'i çalıştırıyor? | `5f927b2f7e574047ca086416380b0d3ff7899762`, 1 Aralık 00:10:26 TSİ'den beri canlı. V3.7 rollout yapılmamış. |
| PostgreSQL'de bugün ve son 7 günde kaç maç var? | Bugün **0**, son 7 günde **9**. Dokuzunun da ActiveMatch durumu FINISHED ve MatchResult durumu FINAL. |
| R2'de bağımsız doğrulanmış kaç FINAL var? | **1**. Bundesliga OpenLigaDB `83156`, 28 Ağustos 2026 kickoff. Son 7/14/30 kickoff günlerinde sayı **0/0/0**. |

## Render deployment ve API

Render servisi Ma-analiz-2, bağlı dal `codex/render-single-service`, otomatik deploy kapalı. Servis askıda değil. Render ayarındaki HTTP health check yolu boş. Git'teki blueprint `/health/live` tanımlıyor. Etkin runtime secret değerleri okunmadı. SQL ve R2 yapılandırmasının erişilebilirliği API health ve doğrudan okumalarla doğrulandı. Etkin Render silme bayrakları ve retention saati `NOT_VERIFIED`. [Render servisi](https://dashboard.render.com/web/srv-dbu6sc0jo6nc738c8dqg) · [Canlı commit](https://github.com/donozoyout-ux/Ma-analiz/commit/5f927b2f7e574047ca086416380b0d3ff7899762) · [Render health davranışı](https://render.com/docs/health-checks)

| GET | Sonuç ve teşhis |
| --- | --- |
| `/health` | 404. Backend bu yolu tanımlıyor. Canlı Next yönlendirmesi `/health/live` ve `/api/v1/*` yollarını geçiriyor. |
| `/health/live` ve `/health/ready` | 200. Readiness yanıtında frontend ve backend `ok`. |
| `/api/v1/health` ve `/api/v1/system/status` | 200. PostgreSQL CONNECTED, şema READY, R2 CONNECTED. |
| `/api/v1/archive/r2/fixture-status` | 404 `Not Found`. Route canlı commit'te yok ve V3.7'de ekleniyor. |
| `/api/v1/match-center/pipeline-status` | 503 `MATCH_DATA_UNAVAILABLE`. Statik route canlı commit'te yok. Dinamik `/{match_id}` deseni bu yolu yakalayabilir. `not-a-uuid` aynı 503'ü verdi, geçerli liste ve history çağrıları 200 döndü. İstisnanın kesin kaynağı `NOT_VERIFIED`. Render log sorgusu da HTTP 503 döndürdü. |
| Geçerli Maç Merkezi liste ve history GET'leri | 200. Aktif ve history listesi `limit=1` ile birer satır döndürdü. Arşiv örneğinin detayında R2 ve 5–1 görüldü. |
| `/api/v1/source-bulletin`, günlük ve yaklaşan R2 fikstürleri | 200. 28 Kasım–8 Aralık OpenLigaDB penceresinde Bundesliga 9 programlanmış ve 8 kaynak beyanı sonucu. 1 Aralık günlük R2 tarih görünümünde 0 satır. |
| Genel `/api/v1/diagnostics` ve `/api/v1/ops/diagnostics` | 404. Servis kontrolü için yukarıdaki health ve system status yolları kullanıldı. |

[Canlı API health](https://ma-analiz-2.onrender.com/api/v1/health) · [Canlı match-center history örneği](https://ma-analiz-2.onrender.com/api/v1/match-center/952969f9-ca6c-4e1a-9ef2-cf7b8f9e578a?source=history) · [Canlı sürüm route tanımı](https://github.com/donozoyout-ux/Ma-analiz/blob/5f927b2f7e574047ca086416380b0d3ff7899762/backend/app/api/match_center.py)

## PostgreSQL envanteri

Render PostgreSQL sorgu yolu, mevcut DATABASE_URL'in işaret ettiği kaynakla eşleşti. Sorgu `transaction_read_only=on` döndürdü. Aşağıdaki pencereler İstanbul kickoff gününe göre ve 1 Aralık dahil. Canlı grubu LIVE, IN_PLAY, IN_PROGRESS, PAUSED ve HT durumlarını kapsıyor. Bütün satırlar OpenLigaDB Bundesliga. Şema revizyonu `0010_active_statistics`.

| Dönem | ActiveMatch | SCHEDULED | LIVE | FINISHED | Diğer | MatchResult | FINAL | SQL doğrulama damgalı FINAL |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 Aralık | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| 25 Kasım–1 Aralık | 9 | 0 | 0 | 9 | 0 | 9 | 9 | 0 |
| 2 Kasım–1 Aralık | 10 | 0 | 0 | 10 | 0 | 10 | 10 | 1 |

Toplam 11 ActiveMatch ve 11 MatchResult mevcut. UUID tekrarı, aynı sağlayıcıda maç veya sonuç kimliği çakışması, maç başına ek sonuç ve aynı kickoff ile birebir isim eşleşmesine sahip mükerrer grup sayıları **0**. Yakın takım adı varyantları bu kontrole dahil değil.

**Yazım kanıtı bulunan son ingest** 30 Kasım 06:21 TSİ. 29 Kasım maçlarında 0 eklenen ve 3 güncellenen ActiveMatch, 3 yazılan MatchResult ve 3 satırlık R2 fikstür makbuzu var. SQL'deki son maç ve sonuç değişikliği bu koşuyla uyumlu. Son başarılı schedule, 1 Aralık 13:44 TSİ'de 30 Kasım günü için **0 ekleme, 0 güncelleme, 0 sonuç** raporladı. İncelenen `job_runs` satırları retention işlerine ait. Son başarılı veri ingest'i için kanıt Actions logu ve SQL satır zamanlarıdır. [Pozitif ingest logu](https://github.com/donozoyout-ux/Ma-analiz/actions/runs/46346415130/job/141609784550) · [Sıfır yazımlı başarılı ingest](https://github.com/donozoyout-ux/Ma-analiz/actions/runs/46629515925/job/142580254404)

## R2 ve bağımsız FINAL

Üretim bucket'ında onaylı 2026–27 OpenFootball günlük prefix'leri ve lifecycle `matches`, `results`, `verification-evidence` alanları okundu. Son 7/14/30 günlük pencereler 1 Aralık dahil. **19** içerik adresli fikstür manifesti ve SQL defterine bağlı **15** Parquet nesnesi denetlendi. Manifestlerde SHA-256 ve kaynak revizyonu, Parquet'te SHA-256, satır sayısı, nesne metadatası ve kimlik kapsamı eşleşti. İncelenen kapsamda checksum hatası, satır sayısı hatası, fikstür kimliği tekrar grubu veya skor çelişkisi bulunmadı. OpenFootball manifest revizyonları `e6744429ee395bc86f247348c6184bb08d4eb361` ve `63df627f3c87ce71708f016522ea236cf74332c3`.

Bundesliga SQL bağlantılı R2 **maç** arşivi 7/14/30 günde **9/10/10** benzersiz maç içeriyor. OpenFootball fikstür sayıları ayrı bir kaynak alanından geliyor. SQL bağlantılı R2 **sonuç** arşivi aynı pencerelerde **0/1/1** benzersiz FINAL içeriyor. Kasım'daki bir FINAL'ın aynı skora sahip iki nesne revizyonu var. Bu maçta SQL `verified_at` damgası var ve bağımsız kanıt yok.

`verification-evidence/` listesinde bir Parquet nesnesi var ve defterle eşleşiyor. Bundesliga `83156` ve Football-Data `565776` kimlikleri, kesin kickoff `2026-08-28T18:30Z`, SQL ve arşivde 5–1, iki gözlem ve `verified_at` zamanı `2026-11-25T20:49:27.310014Z` olarak tutarlı. Gözlem zamanları doğrulama anına göre 15 dakika koşulunu karşılıyor. History API aynı maç için 200, R2 ve 5–1 döndürdü. Ağustos maçı Kasım'da elle doğrulandı. V3.7'nin son iki UTC gününü tarayan günlük akışına dahil olmaz. Kaydedilmiş sağlayıcı politikası ve atıf bilgisi görüldü. Bugünkü sözleşme ve üretim saklama yetkisi `NOT_VERIFIED`. [Bağımsız doğrulama çalışması](https://github.com/donozoyout-ux/Ma-analiz/actions/runs/45698553004/job/139502293744) · [OpenLigaDB lisansı](https://www.openligadb.de/en/license) · [Football-Data koşulları](https://www.football-data.org/about)

**R2 sonuç makbuzu bulunmayan 9 SQL FINAL** aşağıda OpenLigaDB kaynak kimliğiyle verilmiştir.

| Kickoff günü TSİ | Kaynak kimlikleri |
| --- | --- |
| 27 Kasım | 83253 |
| 28 Kasım | 83247, 83250, 83251, 83252, 83254 |
| 29 Kasım | 83246, 83248, 83249 |

## Yedi lig kapsamı

Fixture Count, önceki 1–14 Aralık yayınının iki salt okunur API GET'iyle erişilebilirlik kontrolüdür. Sonuçlar önceki 106 fikstür kanıtıyla aynı kapsamı gösterdi. Yeni veri yazımı veya üretim ingest kanıtı çıkarılmadı. R2 Fixture, geriye dönük OpenFootball manifest satırlarıdır. SQL kolonları bugün/7/30 gün, R2 kolonları 7/14/30 günlük kickoff kapsamıdır. Bağımsız FINAL toplamı kapsam dışı Ağustos arşivini de içerir. [Önceki R2 kanıtı](https://github.com/donozoyout-ux/Ma-analiz/actions/runs/46667835160) · [1–7 Aralık API](https://ma-analiz-2.onrender.com/api/v1/archive/r2/upcoming-fixtures?day=2026-12-01&days=7) · [8–14 Aralık API](https://ma-analiz-2.onrender.com/api/v1/archive/r2/upcoming-fixtures?day=2026-12-08&days=7)

| Lig | Fixture Count | SQL Match Count | SQL FINAL Count | Independently Verified FINAL | R2 Fixture Count | R2 Verified FINAL Count | Last Successful Ingest TSİ | Source License Status | Missing Data | Error Reason |
| --- | ---: | --- | --- | ---: | --- | --- | --- | --- | --- | --- |
| Bundesliga `de.bl1` | 18 | 0/9/10 | 0/9/10 | 1 | 3/3/3 | 0/0/0 | 30 Kasım 06:21 | OpenLigaDB ODbL ve sabit OpenFootball kaynağı. FINAL saklama yetkisi NOT_VERIFIED. | 9 SQL FINAL için R2 sonuç makbuzu | Günlük bağımsız FINAL schedule yok |
| Premier League `en.pl` | 30 | 0/0/0 | 0/0/0 | 0 | 0/0/0 | 0/0/0 | NOT_VERIFIED | Sabit OpenFootball fikstürü | Bağımsız birincil kaynak ve skor saklama kapsamı | INDEPENDENT_SOURCE_NOT_CONFIGURED |
| La Liga `es.1` | 20 | 0/0/0 | 0/0/0 | 0 | 10/10/10 | 0/0/0 | NOT_VERIFIED | Sabit OpenFootball fikstürü | Bağımsız birincil kaynak ve skor saklama kapsamı | INDEPENDENT_SOURCE_NOT_CONFIGURED |
| Serie A `it.1` | 20 | 0/0/0 | 0/0/0 | 0 | 10/20/32 | 0/0/0 | NOT_VERIFIED | Sabit OpenFootball fikstürü | Bağımsız birincil kaynak ve skor saklama kapsamı | INDEPENDENT_SOURCE_NOT_CONFIGURED |
| Ligue 1 `fr.1` | 18 | 0/0/0 | 0/0/0 | 0 | 9/18/27 | 0/0/0 | NOT_VERIFIED | Sabit OpenFootball fikstürü | Bağımsız birincil kaynak ve skor saklama kapsamı | INDEPENDENT_SOURCE_NOT_CONFIGURED |
| Belçika Pro League `be.1` | 0 | 0/0/0 | 0/0/0 | 0 | 0/0/0 | 0/0/0 | NOT_VERIFIED | İncelenen aralıkta güncel kaynak kanıtı yok | Normal sezon ve playoff kapsamı | NO_DATA_IN_CHECKED_SCOPE |
| Süper Lig `tr.1` | — | 0/0/0 | 0/0/0 | 0 | — | 0/0/0 | NOT_VERIFIED | BLOCKED_SOURCE_LICENSE | 2026–27 onaylı fikstür ve sonuç kaynağı | BLOCKED_SOURCE_LICENSE |

Football-Data listesinde Premier League, La Liga, Serie A ve Ligue 1 erişilebilir. Bu kapsam bilgisi, ikinci kaynağın bağımsızlığı veya saklama/yeniden kullanım yetkisi için yeterli kanıt sağlamıyor. Belçika lig ve playoff kapsamı ayrı değerlendirilmeli. [Football-Data kapsamı](https://www.football-data.org/coverage)

## GitHub Actions ve retention

`main` varsayılan dalında 7 schedule tanımı etkin. Saatler TSİ ve cron hedef saatidir. GitHub fiilî çalıştırma zamanları farklı olabilir. Sadece **daily-verified-r2-upcoming** release dalını açıkça checkout ediyor. Bundesliga ingest ve diğer zamanlanmış işler kendi `main` revizyonlarını checkout ediyor. [Schedule kuralları](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#schedule)

| İş | Plan | Son başarı | Son hata veya engel |
| --- | --- | --- | --- |
| Daily verified upcoming fixtures | 07:25 | [1 Aralık 00:24 push](https://github.com/donozoyout-ux/Ma-analiz/actions/runs/46516363217). 12/12 bölüm zaten mevcut, 106 satır geri okundu. | Schedule tetikli run bulunamadı, NOT_VERIFIED. |
| Bundesliga SQL/R2 ingest | 09:10, 21:10, 01:10 önceki gün | [1 Aralık 13:44](https://github.com/donozoyout-ux/Ma-analiz/actions/runs/46629515925). Sıfır yazım. | [29 Kasım 02:39](https://github.com/donozoyout-ux/Ma-analiz/actions/runs/46202643368), QUOTA_EXCEEDED. |
| Match collector | 09:19, 21:19 | [30 Kasım 22:16](https://github.com/donozoyout-ux/Ma-analiz/actions/runs/46493342947), salt okunur rapor. | Başarısız schedule bulunamadı. |
| Render keepalive | Her saat :03, :13, :23, :33, :43, :53 | [1 Aralık 09:46](https://github.com/donozoyout-ux/Ma-analiz/actions/runs/46593033725), health kontrolü. | Başarısız schedule bulunamadı. |
| Source snapshots | 08:15, 20:15 | [1 Aralık 10:45](https://github.com/donozoyout-ux/Ma-analiz/actions/runs/46601032727), kaynak artifact akışı. | Başarısız schedule bulunamadı. |
| Retention scheduler | Her saat :02 auto ve :07, :22, :37, :52 archive | [27 Kasım 02:01](https://github.com/donozoyout-ux/Ma-analiz/actions/runs/45908446700). Workflow başarılı, uygulama SKIPPED ve LIVE_DELETE NOT_RUN. | [1 Aralık 15:19](https://github.com/donozoyout-ux/Ma-analiz/actions/runs/46644916368), doğrulama testi hata verdi, retention atlandı. Daha sonraki [tests-only push](https://github.com/donozoyout-ux/Ma-analiz/actions/runs/46668987307) geçti ve retention atlandı. |
| Retention watchdog | Her saat :41 | Başarılı schedule bulunamadı. | [1 Aralık 07:58](https://github.com/donozoyout-ux/Ma-analiz/actions/runs/46579562116), SQL audit tazelik hatası ve storage evidence NOT_VERIFIED. |

İncelenen canlı ingest ve son başarılı retention job logunda iki silme bayrağı **false**, saat ayarı **32**. V3.7 release taslağı workflow'da iki bayrağı **false**, saati **48** tutuyor. `main` hourly auto için repository variable koşulunu hâlâ içeriyor. Değişkenin güncel değeri ve Render runtime override'ları `NOT_VERIFIED`. [Main retention tanımı](https://github.com/donozoyout-ux/Ma-analiz/blob/4dc074a8b63437c4f7bc3b5e79c392fba2d0e992/.github/workflows/retention-scheduler.yml) · [V3.7 retention tanımı](https://github.com/donozoyout-ux/Ma-analiz/blob/994db6892df6630b2fe305bde6bb389d3b7149e8/.github/workflows/retention-scheduler.yml)

## Geriye uyumluluk, migration ve operasyon etkisi

- Release tabanı ile V3.7 OpenAPI karşılaştırmasında mevcut **63 GET** yolu ve mevcut zorunlu parametreler korundu. V3.7, `/api/v1/archive/r2/fixture-status` ve `/api/v1/match-center/pipeline-status` ekliyor. Kaynak bülteni, günlük/yaklaşan R2 arşivi, maç listesi/detay ve V2/V3 analiz sözleşmeleri için izole pytest **65 geçti, 1 atlandı**, frontend **157 geçti**. PR #108 güncel head'de 6 workflow, 11 başarılı iş ve 1 koşullu atlama var. [PR #108 kontrolleri](https://github.com/donozoyout-ux/Ma-analiz/pull/108/checks)
- Aktif commit, release tabanı ve adayın Alembic başı `0010_active_statistics`. Aday diff'i model, migration ve Render blueprint dosyalarına dokunmuyor. Üretim SQL revizyonu aynı. Bu kod değişikliği için migration gerekmiyor.
- Release merge'i, sonraki `main` fixture schedule çalışmasının checkout edeceği kodu değiştirir. Mevcut cron ve `upcoming_r2_ingest.py` değişmiyor. `read_day` manifest doğrulaması korunuyor. Değişen yaklaşan fikstür API'si workflow'un geri okuma yoludur. Release'e özel R2 push işinin path filtresi yalnız kendi workflow dosyasını izliyor ve #108 bu dosyayı değiştirmiyor. Bundesliga SQL ingest `main` üzerinde kalır. Bu merge bağımsız FINAL için schedule eklemez. [Main fixture schedule](https://github.com/donozoyout-ux/Ma-analiz/blob/4dc074a8b63437c4f7bc3b5e79c392fba2d0e992/.github/workflows/daily-verified-r2-upcoming.yml) · [PR #108 diff](https://github.com/donozoyout-ux/Ma-analiz/pull/108/files)

## Yayın öncesi ve sonrası salt okunur smoke

1. **Önce.** Render live SHA, `/health/live`, `/health/ready`, `/api/v1/health`, iki durum API'sinin mevcut durum kodu, yedi lig için fixture filtreleri, aktif/history liste ve Bundesliga `83156` history 5–1 sonucunu kaydet. SQL ve R2 sayılarını aynı tarih penceresinde tekrar oku. Main/Render silme bayraklarını ve 32/48 saat farkını doğrula. Mevcut rollback artifact'inin seçilebilirliğini kontrol et.
2. **Sonra.** Yetkili deploy tamamlanırsa canlı SHA'yı kaydet. Eski GET'lerde aynı durum kodlarını ve yanıt sözleşmelerini doğrula. İki yeni endpoint'in kayıt/kanıt yokluğunu açıkça göstermesini bekle. Yedi filtreyi, Belçika boş durumunu, Süper Lig lisans engelini, fikstürlerde tekilleştirmeyi ve V2/V3 Analiz Et bağlantılarını 390 px ve 1440 px'de kontrol et.
3. **Durdurma ve rollback eşiği.** Health/readiness 200 kaybı, eski geçerli GET'lerde yeni 4xx/5xx, fixture kaybı/tekrarı, history skoru veya kanıt uydurulması rollout'u durdurur. Önceki çalışan hedef `5f927b2f7e574047ca086416380b0d3ff7899762` (`dep-dc6ubjm7bikc738da21g`). Ondan önceki deactivated `253da05e58b46100b09308b943e6c139701ffe68` (`dep-dc6u67afngtc73eqkjb0`). Artifact uygunluğu NOT_VERIFIED. Render rollback, Actions checkout dalını veya dış PostgreSQL/R2 durumunu geri almaz. [Render rollback koşulları](https://render.com/docs/rollbacks)

## Karar

- **MERGE_READY — kod ve release dalı incelemesi.** Güncel CI yeşil, API uyumluluğu ve migration gerekmemesi kanıtlandı. Render otomatik deploy kapalı. Release'i izleyen mevcut R2 işi için üstteki etki değerlendirmesi geçerlidir.
- **DEPLOY BLOCKED.** Etkin silme bayrakları ve 32/48 saat politikası teyit edilmeli. Başarısız retention ve watchdog için güncel salt okunur makbuz gerekir. Yeni durum API'leri üretimde henüz ölçülemedi ve kaynak saklama koşulu açık. Bağımsız arşiv 1 eski Bundesliga örneğini kapsıyor, yakın tarihteki 9 SQL FINAL için sonuç makbuzu yok.

Bu denetimde üretim SQL veya R2 yazma/silme, migration, deploy, merge, workflow tetikleme, cron, variable ve environment değişikliği yapılmadı. V3.8 draft PR'ın kapsamı Markdown ve JSON kanıt dosyalarıdır.
