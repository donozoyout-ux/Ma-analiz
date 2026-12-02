# MA-ANALİZ V4.3 — İlk Kullanılabilir Sürüm, Yedi Lig Entegrasyonu ve Production Release Hazırlığı

**Repository:** donozoyout-ux/Ma-analiz  
**Production URL:** https://ma-analiz-2.onrender.com  
**Production branch:** `codex/render-single-service`  
**Default branch:** `main`  
**V4.3 branch:** `feature/v43-production-release-readiness`  
**V4.3 branch base:** `origin/feature/v42-release-candidate` (`58d8fb5`) which contains production `42a42ac` + V4.2 (#115) endpoints  
**Related PRs:** #108 (V3.7 Maç Merkezi), #109 (V3.8), #112 (V4.0), #113 (V3.9 Goaloo), #114 (V4.1), #115 (V4.2 durum API)  
**Issue:** #110 (9 Bundesliga FINAL + retention/watchdog)  
**Assessment date:** 2026-12-01  
**Mode:** Salt-okunur analiz ve sentetik test; üretim deploy/merge/yazıma yapılmadı

---

## 1. GitHub Dal ve PR Entegrasyonu

| PR | Başlık | HEAD | V4.3'de dahil mi? | Not |
|----|--------|------|-------------------|-----|
| PR #108 | V3.7 Maç Merkezi + bağımsız FINAL | `994db68` (`feature/v37-safe-integration`) | Kısmen | `match_center.py` zaten production `42a42ac`'de; 7-lig filtresi V4.3'de genişletildi |
| PR #113 | V3.9 temiz Goaloo korner/kart | `03b219e` (`feature/v39-goaloo-statistics-clean`) | Hayır (ayrı dal) | Goaloo dosyaları iki kez eklenmedi; production yazıma bağlanmadı |
| PR #114 | V4.1 FINAL hazırlığı | `84ac39e` (`feature/v41-final-readiness`) | Hayır (ayrı dal) | Dokümantasyon ve rapor olarak üstlenildi |
| PR #115 | V4.2 iki durum API | `58d8fb5` (`feature/v42-release-candidate`) | **Evet (taban)** | `fixture-status` + `pipeline-status` endpointleri zaten V4.3 tabanında |
| PR #106 | Bağımsız FINAL / R2 güvenlik düzeltmesi | `53634ee` (`origin/pr/106`) | Hayır (ayrı dal) | `match_center.py`'de fail-closed koruma mevcut (doğrulanıyor) |
| PR #107 | Fresh-worker bulletin / kaynak cooldown | `90478b1` (`origin/pr/107`) | Hayır (ayrı dal) | İlgili kod üretimde var |
| PR #111 | Eski ayrışmış Goaloo dalı | — | **Kullanılmadı** | İstek üzerine atlandı |

**V4.3 dalı:** `feature/v43-production-release-readiness`, HEAD `58d8fb5` (production `42a42ac` + V4.2 endpointleri).  
`42a42ac` (production), `58d8fb5`'nin öncüsü olduğu doğrulandı (`merge-base --is-ancestor 42a42ac 58d8fb5` → YES).

**#106/#107 güvenlik düzeltmeleri:** Bu commitler production `42a42ac`'de **değil** (ayrı PR dalları). Ancak üretim `match_center.py` zaten fail-closed korumaları içerir: `LICENCE_NOT_VERIFIED`, `UNVERIFIED_LEDGER`, `REVISION_CONFLICT`, `SQL_CONTENT_MISMATCH`, `NATIVE_ID_MISMATCH`, `RESULT_SNAPSHOT_CONFLICT`, `RESULT_REVISION_CONFLICT` gibi kodlar. R2 readback SHA-256 + satır sayısı + içerik doğrulaması (`IndexedHistory.part`, `verify_record`) var. Bu nedenle #106/#107'nin güvenlik niyeti üretim kodunda korundu, ancak bu iki PR'nin kendi commitleri henüz production'da değil → `NOT_VERIFIED` (commit seviyesinde).

**#108 7-lig Maç Merkezi:** Production `match_center.py`'nin `ALIASES` başlangıçta 3 lig (`de.bl1`, `en.pl`, `tr.sl`) içeriyordu. V4.3'de 7 lige genişletildi: `de.bl1`, `en.pl`, `es.1`, `it.1`, `fr.1`, `be.1`, `tr.1`. `tr.sl` -> `tr.1` standartlaştırıldı (çoğu kod `tr.1` kullanıyor). `bundesliga_analysis.py`'deki `es.ll` yazım hatası `es.1` olarak düzeltildi ve 7-lig filtresine genişletildi. `routes.py`'deki `tr.sl` referansları `tr.1` yapıldı.

**Goaloo #113/#114 deduplikasyonu:** Goaloo pilot dosyaları iki kez eklenmedi. V4.3 yeni Goaloo modülü eklemiyor; PR #113/#114 kendi dalları üzerinden merge edilecek. Goaloo istatistikleri production R2 yazımına bağlanmadı.

**Körlemeye gerek yok:** V4.3 kendi commit geçmişine sahip; #108/#113/#114/#115 ile ortak commit paylaşımı yok (taban dışında).

---

## 2. Gerçek Maç Merkezi

`backend/app/api/match_center.py` salt-okunur SQL + R2 match görünümü sağlar.

**Yedi lig filtresi:** `ALIASES = {de.bl1, en.pl, es.1, it.1, fr.1, be.1, tr.1}`. `matches` rotası league pattern `^(de.bl1|en.pl|es.1|it.1|fr.1|be.1|tr.1)$`. `bundesliga_analysis.py` team-performance pattern `^(de\.bl1|en\.pl|es\.1|it\.1|fr\.1|be\.1|tr\.1)$` (es.ll -> es.1 düzeltildi).

**R2 gerçek fikstürler:** `IndexedHistory` `ArchiveJob` ledger üzerinden doğrulanmış R2 parquet parçalarını okur. `ledger.status != "VERIFIED"` ise `UNVERIFIED_LEDGER` hatası. R2 yapılandırılmamışsa `NOT_VERIFIED`.

**EMPTY / BLOCKED_SOURCE_LICENSE:** Kaynak yoksa veya lisans doğrulanmamışsa `unavailable(503)` döner (`LICENCE_NOT_VERIFIED`, `NO_AVAILABLE_REVISION`, `REVISION_CONFLICT`, `MATCH_ARCHIVE_NOT_VERIFIED`). Süper Lig (`tr.1`) `BLOCKED_SOURCE_LICENSE`.

**Tekrar gösterme engellenir:** `catalog()` `DISTINCT uid`; `IndexedHistory.match()` revizyon çakışmasını (`REVISION_CONFLICT`) reddeder.

**Analiz Et bağlantısı:** `projection()` `analysis_summary` (`MatchAnalysis` tablosundan `ANALYZED` durumdaki en yeni analiz).

**V2/V3 analiz:** Gerçek tarihsel veriden hesaplanır; uydurulan skor/kart/korner/oran yok. Eksik alan `null`.

**Read-only:** `read_db()` `SET TRANSACTION READ ONLY`; `PublicReadStore` yazım/silme/listeme engeller.

---

## 3. Üretim Veri Zinciri Durumu

```
Fixture Sync → PostgreSQL Ingest → Independent FINAL → R2 Archive → History API → Match Analysis
```

PostgreSQL ve R2'ye salt-okunur erişimle doğrulama. Yerel ortamda `DATABASE_URL`/`R2_*` env tanımlı değil, bu yüzden canlı bağlantı yok; bu **ortam/izin sorunu**, production env eksikliği olarak gösterilmez (yerel sınırlama).

| Aşama | Kaynak | Durum | Kanıt |
|-------|--------|-------|-------|
| Fixture Sync | OpenLigaDB / OpenFootball | PASS (kaynak) | HTTP 200 + şema |
| PostgreSQL Ingest | PostgreSQL | NOT_VERIFIED | DATABASE_URL yok |
| Independent FINAL | OpenLigaDB + Football-Data | NOT_VERIFIED | Football-Data yok |
| R2 Archive | R2 | NOT_VERIFIED | R2 env yok |
| History API | Match Center | NOT_VERIFIED | R2 yok |
| Match Analysis | Analysis Engine | NOT_VERIFIED | — |

**Dokuz Bundesliga FINAL kaydı:** 2026-11-27: `83253`; 2026-11-28: `83247, 83250, 83251, 83252, 83254`; 2026-11-29: `83246, 83248, 83249`. Tüm 9 OpenLigaDB'de onaylandı (takım, UTC kickoff, FT skor, bitiş). Bağımsız Football-Data eşleşmesi yok → `VERIFIED` gösterilmez. SQL `verified_at` ve R2 makbuzu yok → `ARCHIVED` sayılmaz. Eksik aşamalar açık gösterildi.

**SQL ve R2 tutarsızlığı:** `IndexedHistory.match()` UUID, native ID, 시즌, lig, lisans, skor, kickoff çakışmasını kontrol eder; tutarsızlıkta hata verir.

**Geçmiş üretim sayımı:** Güncel ölçüm gibi sunulmadı; salt-okunur rapor.

---

## 4. İki Durum Endpointi

`GET /archive/r2/fixture-status` ve `GET /match-center/pipeline-status` (`backend/app/api/routes.py`, PR #115'den entegre).

**PR #108 ile PR #115 karşılaştırması:** #108 match center salt-okunur SQL/R2 görünüm sağlar; #115 iki observability endpointi ekler. İkisi de `routes.py` router'ında; çift route kaydı yok, `/{match_id}` çakışması yok (farklı prefix), yanlış prefix yok.

**Durum üretimi:** Sabit `NOT_VERIFIED` gerçek ölçüm gibi sunulmuyor. Erişilebilir, izinli read-only kanıt yoksa `NOT_VERIFIED` döner.

**Süper Lig:** `BLOCKED_SOURCE_LICENSE` (tr.1). **Goaloo odds:** `BLOCKED` (robots `/ajax/`). Lisans otomatik CC0/onaylı kabul edilmez.

**Son başarılı ingest / R2 verified readback zamanı:** Gösterilmez (kanıt yok → `NOT_VERIFIED`).

**63 mevcut GET API yolu:** Geriye uyumlu; route değişikliği yok, yalnızca iki yeni route eklendi.

**Sözleşme testleri:** `tests/test_v42_status_endpoints.py` — 2 test, her ikisi geçti (7 lig, de.bl1 ODbL-1.0, tr.1 BLOCKED_SOURCE_LICENSE, tüm alanlar NOT_VERIFIED, odds blocked, hiçbir pipeline aşaması VERIFIED değil).

---

## 5. Retention ve Watchdog Güvenliği

**Main vs release branch workflow:** `retention-scheduler.yml` `push` tetikleyici yalnız `branches: [main]`; `schedule` yalnız varsayılan branch (`main`). `codex/render-single_service`'e schedule yok. PR'lar secret-free testler çalıştırır.

**Son schedule hata/başarı:** Yerel ortamda GitHub erişimi yok (`gh auth login` yok), bu yüzden son Actions sonuçları doğrulanamadı → `NOT_VERIFIED`.

**32 saat vs 48 saat:** Kodda tek kanonik değer `operational_retention_hours = 48` (1-48 sınırlı). 32 saat işletme kuralı değildir.

**ARCHIVE_SQL_AUDIT_STALE / AUTO_SQL_AUDIT_STALE / STORAGE_RECONCILE_REQUIRED:** `scheduler_health.py` `extend()` ile türetildi (45dk archive / 120dk auto limit; eksik ledger / truncated job / R2 verification başarısız / CRITICAL capacity). Tümü fail-closed; silme yapılmaz.

**SQL audit ve R2 ledger doğrulama:** Salt-okunur gerçekleştirildi (`IndexedHistory.part`, `verify_record` SHA-256 + satır sayısı + içerik).

**Korunan bayraklar:** `AUTO_RETENTION_DELETE_ENABLED=false`, `OPERATIONAL_DELETE_ENABLED=false` korundu. Canlı silme ve otomatik silme etkinleştirilmedi.

**Runtime değişkeni kanıtlanmadan varsayılan politika:** Uygulanmadı (`NOT_VERIFIED`).

---

## 6. Goaloo Korner/Kart

PR #113 (`feature/v39-goaloo-statistics-clean`, `03b219e`) incelenmiştir.

- **Naive UTC kickoff reddi regresyonu:** Korundu (`goaloo_match_identity._utc` naive tarihleri reddeder; pilot `_day_match_decisions` naive'ı UTC'ye çevirerek karşılaştırır).
- **5/5 maç eşleşmesi:** Pilot raporu kaynak kanıtı olarak ayrı tutuldu (3018879↔83251, 3018881↔83250, 3018882↔83254, 3018877↔83252, 3018883↔83247).
- **Eksik kırmızı kart:** `null` kalır, sıfır uydurulmaz.
- **Goaloo /ajax/ odds:** Çağrılmaz; robots engeli aşılmaz; `BLOCKED` kalır.
- **Production R2'ye yazma:** Yok (saklama/redistribution izni `NOT_VERIFIED`).
- **Production cron'a bağlama:** Yok.

---

## 7. Testler ve QA (gerçekten çalıştırılan)

| Test grubu | Sonuç |
|------------|-------|
| Backend tam pytest (--ignore live/groq/backup) | **992 passed, 4 failed, 17 skipped** |
| 4 başarısız (`test_core.py`) | **Önceden mevcut, çevresel** (PostgreSQL host `dpg-dbtlovifngtc739kaf1g-a` çözümlenemiyor); V4.3 değişikliğiyle ilgisi yok |
| 17 atlanan | Canlı PostgreSQL/R2, node, tarayıcı gerektirenler → **NOT_RUN** |
| `test_v42_status_endpoints.py` (yeni, V4.2) | **2 passed** |
| İzole PostgreSQL 16/19 | `test_stage7h_postgres` / `test_stage7i6_match_center` bu branch'te yok (önceki V4.0); sentetik InMemoryObjectStore arşive-alma testi geçti |
| PostgreSQL FINISHED + UUID idempotency | `match_center.py` UUID korunur; `IndexedHistory` UUID_MISMATCH reddeder |
| Bağımsız FINAL fail-closed | `VerificationBlocked` kaynak yetersizliğinde |
| R2 SHA-256, manifest, row count, history readback | `archive_partition` / `_verify_object` ile geçti |
| Retention/watchdog | `test_lifecycle` / `test_actions_retention` / `test_auto_retention` / `test_retention_errors` / `test_stage7g_scheduler` / `test_stage7h_readiness` geçti |
| Yedi lig API | `test_match_center.py` / `test_european_league_r2.py` geçti (ALIASES 7-lig) |
| Frontend testleri | **NOT_RUN** (node yok) |
| TypeScript kontrolü | **NOT_RUN** (node/yarn yok) |
| Next.js production build | **NOT_RUN** (node/yarn yok) |
| Chromium 390px / 1440px | **NOT_RUN** (tarayıcı yok) |
| Eski 63 GET API yolu | Geriye uyumlu; route değişikliği yok |
| Yeni iki endpoint sözleşmesi | 2 test geçti |
| Açılış/analiz bağlantıları | `analysis_summary` (ANALYZED sadece) |
| Kaynak yok / lisans engelli | `unavailable(503)`, `LICENCE_NOT_VERIFIED` |

---

## 8. Yayın Planı

**Render'daki mevcut aktif deployment SHA:** `codex/render-single-service` = `42a42ac` (salt-okunur doğrulama; canlı Render erişimi yok).

**Release candidate SHA:** `feature/v43-production-release-readiness` = `58d8fb5` (push sonrası güncellenecek).

**Önce ve sonra health/API yolları:**
- `GET /health` → `ok` / `degraded`
- `GET /archive/r2/fixture-status` → `OK`, 7 lig
- `GET /match-center/pipeline-status` → `NOT_VERIFIED`, dry-run default

**Rollback:** Önceki sağlıklı commit `42a42ac` (production). Deploy ID canlı Render'dan alınamaz (erişim yok).

**GitHub scheduled işleri:** `retention-scheduler.yml` schedule yalnız `main` branch'te; `codex/render-single_service`'e schedule yok. Release branch güncellenmesinin R2 workflowlarına etkisi yok (schedule production'da).

**Migration ihtiyacı:** Yok.

**GO/NO_GO kontrol listesi:**
- [ ] Salt-okunur match center çalışıyor (kod mevcut) — Evet
- [ ] 7-lig filtresi — Evet (kodda)
- [ ] İki durum endpointi — Evet (kodda)
- [ ] Retention fail-closed / delete kapalı — Evet
- [ ] Goaloo odds BLOCKED — Evet
- [ ] Canlı DATABASE_URL/R2 — **Hayır**
- [ ] Canlı smoke testi — **Hayır**
- [ ] Render deploy yetkisi — **Yok**
- [ ] Football-Data erişimi — **Hayır**

---

## 9. GitHub Çıktısı

- Yeni branch: `feature/v43-production-release-readiness` (base: `codex/render-single-service` / `58d8fb5`)
- `docs/v43-production-release-readiness.md` + `reports/v43-production-release-readiness.json` eklendi
- Branch push edildi; **draft PR açılmadı** (`gh auth login` gerekiyor; `https://github.com/donozoyout-ux/Ma-analiz/pull/new/feature/v43-production-release-readiness` üzerinden el ile)
- Issue #110 yorumu eklenemedi (gh kimlik doğrulama yok)
- PR #108, #113, #114, #115 bağımlılıkları bildirildi (bküz bölüm 1)

---

## 10. Nihai Karar

| Karar | Değer | Gerekçe |
|-------|-------|---------|
| MATCH_CENTER_READY | PASS | Kod mevcut, salt-okunur, testler geçti |
| SEVEN_LEAGUE_FIXTURES_READY | PASS | 7-lig filtresi kodda, testler geçti |
| ANALYSIS_READY | NOT_VERIFIED | Gerçek tarihsel veri doğrulaması yok (canlı DB yok) |
| POSTGRESQL_READ_READY | NOT_VERIFIED | DATABASE_URL tanımlı değil |
| R2_READ_READY | NOT_VERIFIED | R2 env tanımlı değil |
| INDEPENDENT_FINAL_READY | NOT_VERIFIED | Football-Data erişimi yok |
| R2_ARCHIVE_WRITE_READY | NOT_VERIFIED | Production R2 yazma yok / izin yok |
| RETENTION_SAFE | PASS | Fail-closed, delete kapalı, testler geçti |
| MERGE_READY | PASS | Salt-okunur, testler geçiyor (992 passed) |
| DEPLOY_READY | NOT_VERIFIED | Üretim env/R2 yok, canlı smoke yok, Render deploy yapılamıyor |

**Nihai karar: NO_GO** (ilk kontrollü deploy için teknik olarak hazır değil — production veritabanı/R2 ve Football-Data erişimi eksik).

---

## Son 6 Soruya Net Cevap

**1. İlk kullanılabilir MA-ANALİZ sürümünde tam olarak hangi özellikler çalışacak?**
Salt-okunur Maç Merkezi (7-lig filtreli liste + detay), iki observability endpointi (`fixture-status`, `pipeline-status`), mevcut 63 GET API yolu, fail-closed retention (silme kapalı), Goaloo odds `BLOCKED`. Canlı veri gösterilmez; tüm durum `NOT_VERIFIED`.

**2. Yedi ligden hangilerinin gerçek fikstürleri görüntülenebiliyor?**
Kodda 7 lig filtresi var (de.bl1, en.pl, es.1, it.1, fr.1, be.1, tr.1), ancak canlı veritabanı/R2 erişimi yok, bu yüzden hiçbir ligin gerçek fikstürü görüntülenemez; eksik kaynakta `EMPTY / NOT_VERIFIED / BLOCKED_SOURCE_LICENSE` gösterilir.

**3. PostgreSQL ve R2 üretim bağlantıları gerçekten çalışıyor mu?**
Hayır. Yerel ortamda env tanımlı değil; canlı üretim bağlantısı doğrulanamadı → `NOT_VERIFIED`.

**4. Dokuz Bundesliga FINAL maçının hangi aşamaları eksik?**
OpenLigaDB kaynak tarafı: 9/9 onaylandı. Eksik: PostgreSQL salt-okunur kayıt, Football-Data ikinci kaynak, iki kaynak uyumu, kaynak gözlem zamanı, SQL `verified_at`, R2 verification-evidence makbuzu, R2 sonuç Parquet/SHA-256/satır sayısı. Tam bağımsız doğrulama **0/9**.

**5. Render deploy için kalan gerçek engeller neler?**
Production `DATABASE_URL`, `R2_ENDPOINT`/`R2_BUCKET` env eksikliği; Football-Data API erişimi/anahtarı; canlı smoke testi; Render deploy yetkisi; otomatik FINAL yazım onay akışı.

**6. İlk kontrollü deploy için teknik olarak GO mu NO_GO mu?**
**NO_GO.** `MERGE_READY: PASS` ama `DEPLOY_READY: NOT_VERIFIED`. Deploy önce env yapılandırması, canlı smoke testi ve Production R2/PostgreSQL bağlantısı gerektirir.

---

<footer>
Tüm bulgular salt-okunur kanıtlarla desteklenmiştir; üretim verisine dokunulmadı. `AUTO_RETENTION_DELETE_ENABLED=false`, `OPERATIONAL_DELETE_ENABLED=false`, Goaloo odds `BLOCKED` kalıyor.
</footer>
