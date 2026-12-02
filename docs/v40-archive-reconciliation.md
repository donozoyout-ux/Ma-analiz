# MA-ANALİZ V4.0 arşiv uzlaştırması

Denetim 2 Aralık 2026 TSİ. Kapsam 27–29 Kasım Bundesliga FINAL adayları, mevcut retention işleri ve Goaloo ID 8 pilotu. [Issue #110](https://github.com/donozoyout-ux/Ma-analiz/issues/110) · [JSON raporu](../reports/v40-archive-reconciliation-report.json)

## Dokuz FINAL için üretim kanıtı

Render PostgreSQL sorgusu `transaction_read_only=on` döndürdü. Dokuz kaydın tamamında `ActiveMatch=FINISHED`, `MatchResult=FINAL` ve `verified_at=null`. OpenLigaDB’nin resmi sezon API’si takım yönü, kaynak kimliği, kesin UTC kickoff ve normal süre skorunu **9/9** eşledi. Gözlem başlangıcı tüm satırlar için **2 Aralık 2026 22:22:14 TSİ**. Football-Data API erişim anahtarı bu denetim ortamında yok. İkinci kaynak kimliği, skoru, gözlem zamanı ve saklama yetkisi `NOT_VERIFIED`. Bağımsız doğrulanmış aday **0/9**. [OpenLigaDB sezon API’si](https://api.openligadb.de/getmatchdata/bl1/2026) · [OpenLigaDB lisansı](https://www.openligadb.de/en/license) · [Football-Data koşulları](https://www.football-data.org/about)

| OpenLigaDB ID | Ev | Deplasman | Kickoff UTC | Skor | SQL / verified_at | OpenLigaDB | Bağımsız FINAL | R2 fikstür revizyonu | R2 sonuç ve kanıt |
| --- | --- | --- | --- | --- | --- | --- | --- | ---: | --- |
| 83253 | SV Werder Bremen | Borussia Mönchengladbach | 2026-11-27 19:30 | 3–3 | PASS / null | PASS | NOT_VERIFIED | 3 | NOT_AVAILABLE |
| 83250 | 1. FSV Mainz 05 | 1. FC Union Berlin | 2026-11-28 14:30 | 2–1 | PASS / null | PASS | NOT_VERIFIED | 4 | NOT_AVAILABLE |
| 83251 | Hamburger SV | FC Bayern München | 2026-11-28 14:30 | 0–0 | PASS / null | PASS | NOT_VERIFIED | 4 | NOT_AVAILABLE |
| 83252 | 1. FC Köln | SV 07 Elversberg | 2026-11-28 14:30 | 5–0 | PASS / null | PASS | NOT_VERIFIED | 4 | NOT_AVAILABLE |
| 83254 | SC Paderborn 07 | FC Schalke 04 | 2026-11-28 14:30 | 8–1 | PASS / null | PASS | NOT_VERIFIED | 4 | NOT_AVAILABLE |
| 83247 | VfB Stuttgart | Eintracht Frankfurt | 2026-11-28 17:30 | 2–2 | PASS / null | PASS | NOT_VERIFIED | 4 | NOT_AVAILABLE |
| 83249 | SC Freiburg | RB Leipzig | 2026-11-29 14:30 | 2–2 | PASS / null | PASS | NOT_VERIFIED | 3 | NOT_AVAILABLE |
| 83248 | TSG Hoffenheim | FC Augsburg | 2026-11-29 16:30 | 0–4 | PASS / null | PASS | NOT_VERIFIED | 3 | NOT_AVAILABLE |
| 83246 | Borussia Dortmund | Bayer 04 Leverkusen | 2026-11-29 18:30 | 1–2 | PASS / null | PASS | NOT_VERIFIED | 3 | NOT_AVAILABLE |

2 Aralık’taki R2 LIST/HEAD/GET kontrolü 27 Kasım için **3**, 28 Kasım için **8**, 29 Kasım için **5** fikstür nesnesi buldu. 16 nesnenin SHA-256, satır sayısı ve nesne metadatası SQL makbuzuyla uyumlu. Revizyonlar ayrı nesnelerdir ve dokuz maç kimliğiyle ilişkilidir. `results/` ve `verification-evidence/` bu kapsamda boş. **9/9 sonuç arşivi eksik**. Sonuç SHA-256 ve satır sayısı uygulanamaz. Dokuz adayın arşiv durumu `BLOCKED`.

## Retention ve watchdog

| Çalışma | Kanıt |
| --- | --- |
| [1 Aralık eski scheduler hatası](https://github.com/donozoyout-ux/Ma-analiz/actions/runs/46644916368) | Önceki commit’te zaman bağımlı test düştü ve retention çalışmadı. |
| [2 Aralık güncel archive işi](https://github.com/donozoyout-ux/Ma-analiz/actions/runs/46866617128/job/143410236041) | `main` commit’i `4dc074a`. Validate geçti. Üretim işi `PARTIAL` ve workflow `FAILED`. SQL audit ile log aynı çalışmayı gösteriyor. 9 fikstür nesnesi yazıldı, 9 sonuç `MATCH_RESULTS_RESULT_NOT_VERIFIED` ile tutuldu, `LIVE_DELETE=NOT_RUN`, silinen 0. Bu, denetimden bağımsız çalışan mevcut schedule’ın sonucudur. |
| [2 Aralık auto işi](https://github.com/donozoyout-ux/Ma-analiz/actions/runs/46788701509/job/143145810951) | Workflow başarıyla tamamlandı. SQL audit `SKIPPED / DRY_RUN`, silinen 0. |
| [2 Aralık watchdog](https://github.com/donozoyout-ux/Ma-analiz/actions/runs/46777233438/job/143105808982) | İzleme, yukarıdaki güncel auto ve archive işlerinden önce çalıştı. Archive ve auto için bağlanan son başarılı SQL audit’ler 27 Kasım TSİ tarihliydi. Yaşları 45 ve 120 dakika sınırını aştı. Storage kanıtı `NOT_VERIFIED`, gerçek readback zamanı null, kapasite sağlıklı, eksik ledger ve çalışan iş 0. Eski watchdog’un tekil storage blocker’ı logda belirlenemedi. Güncel archive işi dokuz sonucu açıkça doğrulama eksikliğiyle tuttu. |

`main` üzerindeki schedule workflow’ları varsayılan dalda çalışır. İncelenen scheduler loglarında **32 saat** ve iki silme bayrağı **false**. PR #108’in release workflow’u **48 saat** ve sabit **false/false** kullanıyor. Fark 32–48 saat arasındaki kayıtların retention kapsamını değiştirir. `main` saatlik auto repository variable koşulunu içeriyor. Değişken ve Render runtime override değerleri `NOT_VERIFIED`. Bu çalışmada workflow, cron, variable, ortam veya canlı SQL audit değiştirilmedi. [Main workflow](https://github.com/donozoyout-ux/Ma-analiz/blob/4dc074a8b63437c4f7bc3b5e79c392fba2d0e992/.github/workflows/retention-scheduler.yml) · [V3.7 release workflow](https://github.com/donozoyout-ux/Ma-analiz/blob/994db6892df6630b2fe305bde6bb389d3b7149e8/.github/workflows/retention-scheduler.yml) · [GitHub schedule](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#schedule)

## Goaloo korner ve kart

28 Kasım Bundesliga ID 8 pilot raporundaki Goaloo → OpenLigaDB çiftleri `3018879→83251`, `3018881→83250`, `3018882→83254`, `3018877→83252`, `3018883→83247`. Kayıtlı beş eşlemenin ev/deplasman etiketleri ve skorları güncel OpenLigaDB gözlemiyle uyumlu. Goaloo tarafının ham kickoff ve istatistik gözlemleri bu denetimde yeniden okunmadı ve `NOT_VERIFIED`. Sentetik testler iki takımın köşe vuruşu ve kart alanlarının sırasını, gerçek sıfırın korunmasını, eksik kırmızı kartın `null` kalmasını, belirsiz eşleşmenin reddini ve Parquet ile manifest’in her tekrar okumada doğrulanmasını kapsadı.

Canlı Goaloo çağrısı açılmadı. `/ajax/` odds `BLOCKED`. Gerçek korner/kart verisinin kalıcı saklama ve yeniden dağıtım hakkı `NOT_VERIFIED`, üretim arşivi `BLOCKED`. V4.0 pilot işlevi yalnız `InMemoryObjectStore` kabul ediyor.

V3.9 orijinal dalı uzak depoda `29b1ad8` olarak mevcut. #111 draft’ında pilot dışı iki dosya bulunuyor. Ayrı #113 draft’ı iki pilot dosyasıyla sınırlı. V4.0 aynı dosyalarda çevrimdışı çalışma, eksik manifest ve çakışan eşleşme korumaları içeriyor. Bu nedenle draft’ların aynı dosyaları değiştirdiği incelemede dikkate alınmalı. [V3.9 orijinal draft](https://github.com/donozoyout-ux/Ma-analiz/pull/111) · [V3.9 temiz draft](https://github.com/donozoyout-ux/Ma-analiz/pull/113)

## Günlük zincir ve fail-closed koşulları

| Aşama | Kanıt ve kapı |
| --- | --- |
| Fixture Sync | `PASS` · OpenLigaDB ve mevcut R2 fikstürü okundu. Mevcut schedule korunur. |
| PostgreSQL Ingest | `PASS` · 9 SQL FINAL okundu. Tekrar ingest ve UUID koruması izole testte geçti. |
| Independent FINAL | `BLOCKED` · Varsayılan read-only dry-run. UTC gününde en fazla 10 aday. Kimlik, takım, kickoff, taze gözlem veya skor uyuşmazlığında durur. Aynı scope’ta kaynak hatası tekrar çağrıya dönüşmez. |
| Verified R2 Archive | `BLOCKED` · Football-Data erişimi, saklama hakkı ve bağımsız kanıt eksik. Dry-run kaynak eşleşmesini arşiv başarısı saymaz. SQL makbuzu, Parquet checksum ve row count doğrulanmalıdır. |
| History API | `NOT_AVAILABLE` · Dokuz adayın sonuç arşivi yok. İzole zincir R2’den HTTP readback’i doğruladı. |
| Match Analysis | `PASS` · Mevcut frontend regresyon testleri geçti. Dokuz aday için yeni arşiv sonucu yayınlanmadı. |

Günlük job ayrı yetki ve inceleme gerektirir. Mevcut `main` schedule tanımlarını, UTC FINAL penceresini, taze bağımsız kaynak kanıtını ve silme bayraklarını doğrulayan bir dry-run makbuzu gerekir. Prod yazım onayı olsa bile başarı ancak arşiv ve history geri okumasından sonra kaydedilebilir. Bu çalışma cron eklemiyor.

## Testler ve yayın kararı

Tam backend pytest **1064 geçti, 22 atlandı**. Loopback PostgreSQL 19 ve InMemoryObjectStore **5 geçti**, ingest → bağımsız FINAL → Parquet → history HTTP dahil. Bağımsız doğrulama ve arşiv test grubu **25 geçti**, Goaloo sentetik grup **11 geçti**. Checksum, yanlış satır sayısı, eski gözlem, skor uyuşmazlığı, 10 maç sınırı, aynı arşivin yeniden çalışması ve retention/watchdog kapıları kapsandı. Frontend **157 geçti**, TypeScript ve Next.js production build başarılı. 390 px ve 1440 px dahil Chromium **335 kontrol** geçti. Yedi lig filtresi ve Analiz Et bağlantıları doğrulandı.

**V3.7 MERGE_READY** kod düzeyi kararıdır. PR #108 için 6 workflow ve 11 iş başarılı, 1 retention işi koşullu atlandı. Üretim hâlâ `5f927b2` commit’ini çalıştırıyor. **V3.7 DEPLOY BLOCKED.** Kaynak erişimi ve saklama hakkı, doğrulanabilir güncel watchdog/readback makbuzu, 32/48 saat kararı ve etkin main/Render silme kapıları ayrı doğrulanmalıdır. V4.0 draft, #108 tabanını da içerir. [V3.7 kontrolleri](https://github.com/donozoyout-ux/Ma-analiz/pull/108/checks) · [Render](https://dashboard.render.com/web/srv-dbu6sc0jo6nc738c8dqg)

Bu denetim üretim PostgreSQL/R2 verisi, audit kaydı, deployment, merge, migration, cron, GitHub variable veya environment değiştirmedi.
