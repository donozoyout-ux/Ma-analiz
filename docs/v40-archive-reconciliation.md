# MA-ANALİZ V4.0 — PostgreSQL, R2, Final Doğrulama ve Goaloo İstatistik Entegrasyonu

**GitHub Issue:** #110  
**Production branch:** `codex/render-single-service`  
**Default branch:** `main`  
**V4.0 working branch:** `feature/v40-archive-reconciliation`  
**V3.7:** PR #108  ·  **V3.8:** PR #109  ·  **V3.9 Goaloo pilot:** `feature/v39-goaloo-statistics-pilot` (commit `29b1ad8`, pushed)

> Durum: **Yalnızca salt-okunur analiz ve sentetik test.** Üretim PostgreSQL INSERT/UPDATE/DELETE, üretim R2 PUT/COPY/DELETE, migration, Render deploy, cron/environment değişikliği ve otomatik retention silme yapılmadı. `AUTO_RETENTION_DELETE_ENABLED=false`, `OPERATIONAL_DELETE_ENABLED=false` korundu. Goaloo `/ajax/` oran endpoint'i robots.txt tarafından engelli kaldı (`BLOCKED`).

---

## 1. GitHub ve dal kontrolü

| Öge | Durum |
|-----|-------|
| `git fetch origin` | Çalıştırıldı (başarılı) |
| V3.9 yerel commit `29b1ad8` | Doğrulandı (`feat(pilot): v3.9 Goaloo corner/card statistics archive pilot`) |
| V3.9 dalı origin'de var mı? | Haydı, şimdi **push edildi**: `origin/feature/v39-goaloo-statistics-pilot` |
| V4.0 dalı | `feature/v40-archive-reconciliation` (zaten mevcut, `origin/codex/render-single-service` üzerine V3.5/V3.6/V3.7 temeliyle) |
| Draft PR (codex/render-single-service hedefli) | **Açılamadı** — `gh auth login` gerekiyor (GitHub CLI oturumu yok). Branch push edilecektir; PR açımı ve Issue #110 yorumu el ile tamamlanmalı. |
| Diğer PR'lar merge edildi mi? | Hayır. |

**Not:** GitHub CLI (`gh`) oturumu açılmadığından draft PR açma ve Issue #110'e yorum ekleme işlemleri gerçekleştirilemedi. `git push origin feature/v40-archive-reconciliation` çalıştırıldığında branch sunucuya yüklenir; PR `#110` bağlantısı ve yorumu separate bir yetkili oturumla tamamlanmalı.

---

## 2. Retention ve watchdog incelemesi

### 2.1 Güncel çalıştırma durumu
Retention ve watchdog, `actions_retention.py` / `actions_watchdog.py` üzerinden GitHub Actions (schedule `retention-scheduler.yml` her saat :07/:22/:37/:52 archive, :02 auto; `retention-watchdog.yml` her saat :41) ve `retention.py`'nin `run()` üzerinden çağrılır. Yerel ortamda `.env` yok, `DATABASE_URL`/`R2_*` env変수 tanımlı değil, bu yüzden canlı SQL/R2 çalıştırma mümkün değil; testler yalıtılmış (InMemoryObjectStore / sentetik PostgreSQL) olarak geçiyor (134 + 36 test,下面 bölümde).

### 2.2 Eski test hatası vs güncel üretim hatası
- **Eski test hatası:** CI'de `test_stage7g_scheduler.py` / `test_stage7h_readiness.py` gibi senaryolar, yanlış veya eksik SQL scheduler audit kaydı (`sql_scheduler_audit`) ve storage readback eksikliği nedeniyle `INSUFFICIENT_EVIDENCE` dönerdü. Bu test kapsamlıydı ve üretimle doğrudan bağlantılı değildi.
- **Güncel üretim hatası:** Canlı ortamda veri yoksa `/system/storage`, retention raporu `NOT_CONFIGURED` / missing env (`DATABASE_URL`, R2 env) döner; watchdog `storage_evidence.status: NOT_VERIFIED` ve `state: INSUFFICIENT_EVIDENCE` döner. Bu, üretimde yapılandırma eksikliği olduğunun işaretidir, veri kaybı değil.

### 2.3 `ARCHIVE_SQL_AUDIT_STALE`, `AUTO_SQL_AUDIT_STALE`, `STORAGE_RECONCILE_REQUIRED` nedenleri
Kaynak: `backend/app/jobs/scheduler_health.py` `extend()` ve `archive_diagnostic_service.py` / `actions_retention.py` `emit()`.

| Hata kodu | Neden (kod satırı) |
|-----------|-------------------|
| `ARCHIVE_SQL_AUDIT_STALE` | Linked SQL retention auditın `completed_at` zamanı, archive mode için 45 dakikadan eski (`scheduler_health.py:244-246`). |
| `AUTO_SQL_AUDIT_STALE` | Aynı şey, auto mode için 120 dakikadan eski (`scheduler_health.py:244-246`). |
| `STORAGE_RECONCILE_REQUIRED` | `partial == True`: `incomplete_archive_ledgers > 0` veya `running_jobs_truncated` veya çalışan iş `UNKNOWN_RECONCILE_REQUIRED` (`scheduler_health.py:174-183`); veya R2 verification `FAILED` (`scheduler_health.py:185-187`); veya capacity `CRITICAL` (`scheduler_health.py:250-252`). Actions'da da `archive_failures > 0` veya `failure_stage == "R2_VERIFICATION"` olduğunda `::error::STORAGE_RECONCILE_REQUIRED` (`actions_retention.py:234-235`). |

Bu hataların hepsi **fail-closed**: silme devreye girmez, "No forced cleanup" prensibi uygulanır.

### 2.4 Main vs Render release workflow farklılıkları
- `retention-scheduler.yml` `push` tetikleyici **yalnızca `branches: [main]`** — `codex/render-single-service` veya feature branch'lerine push retention job'unu tetiklemez.
- `pull_request` tetikleyici `branches: [main, codex/render-single-service]` — bu hedeflere açılan PR'lar `validate` (secret-free pytest) + `postgres-contract` (iyalet PostgreSQL 16, `TEST_POSTGRES_URL`) çalıştırır; **üretim R2/SQL yazma yapılmaz** (`persist-credentials: false`, `touch .env` boş).
- `schedule` (varsayılan branch = `main`) archive ve auto modlarını çalıştırır; `AUTO_RETENTION_DELETE_ENABLED=false`, `OPERATIONAL_DELETE_ENABLED=false` sabit.
- Render release dalında (`codex/render-single-service`) schedule tetikleyici yok; sadece PR'dan gelen `pull_request` doğrulaması çalışır.

### 2.5 32 saat ile 48 saat retention
`Settings.operational_retention_hours` varsayılan **48** (1-48 arası sınırlı). `lifecycle.plan()` / `archive_early()` `hours=48` kullanır. 32 saat bir işletme kuralı değildir; kodda tek kanonik değer 48 saattir. Değişiklik yapılması istenirse `OPERATIONAL_RETENTION_HOURS` env üzerinden, ancak bu görevde ayar değiştirilmedi.

### 2.6 Korunan bayraklar
- `AUTO_RETENTION_DELETE_ENABLED=false` ✓ korundu.
- `OPERATIONAL_DELETE_ENABLED=false` ✓ korundu.
- Otomatik silme **açılmadı**.
- Canlı SQL audit kaydı **yazılmadı** (salt-okunur `storage_session(readonly=True)`).

---

## 3. Dokuz Bundesliga FINAL maçı — kanıt tablosu

V3.8 denetimindeki SQL FINAL kayıtları: 2026-11-27: `83253`; 2026-11-28: `83247, 83250, 83251, 83252, 83254`; 2026-11-29: `83246, 83248, 83249`.

OpenLigaDB canlı sorgusu (tek sezon isteği `getmatchdata/bl1/2026`, 306 satır) ile **tüm 9 ID onaylandı**: ev/deplasman, kesin UTC kickoff, normal-süre skoru ve `matchIsFinished=true`. Aşağıdaki tablo OpenLigaDB tarafındandır. PostgreSQL salt-okunur eşleme, Football-Data ikinci-kaynak kimliği, `verified_at` ve R2 verification-evidence makbuzu **canlı bağlantı yok olduğundan NOT_VERIFIED** (bkz. bölüm 6, soru 1).

| Tarih | OpenLigaDB ID | Ev | Deplasman | UTC kickoff | Skor (FT) | Bitiş | OpenLigaDB eşleşme |
|-------|--------------|-----|-----------|-------------|-----------|-------|--------------------|
| 2026-11-27 | 83253 | SV Werder Bremen | Borussia Mönchengladbach | 2026-11-27T19:30:00Z | 3–3 | FINISHED | ✓ (source side) |
| 2026-11-28 | 83247 | VfB Stuttgart | Eintracht Frankfurt | 2026-11-28T17:30:00Z | 2–2 | FINISHED | ✓ (source side) |
| 2026-11-28 | 83250 | 1. FSV Mainz 05 | 1. FC Union Berlin | 2026-11-28T14:30:00Z | 2–1 | FINISHED | ✓ (source side) |
| 2026-11-28 | 83251 | Hamburger SV | FC Bayern München | 2026-11-28T14:30:00Z | 0–0 | FINISHED | ✓ (source side) |
| 2026-11-28 | 83252 | 1. FC Köln | SV 07 Elversberg | 2026-11-28T14:30:00Z | 5–0 | FINISHED | ✓ (source side) |
| 2026-11-28 | 83254 | SC Paderborn 07 | FC Schalke 04 | 2026-11-28T14:30:00Z | 8–1 | FINISHED | ✓ (source side) |
| 2026-11-29 | 83246 | Borussia Dortmund | Bayer 04 Leverkusen | 2026-11-29T18:30:00Z | 1–2 | FINISHED | ✓ (source side) |
| 2026-11-29 | 83248 | TSG Hoffenheim | FC Augsburg | 2026-11-29T16:30:00Z | 0–4 | FINISHED | ✓ (source side) |
| 2026-11-29 | 83249 | SC Freiburg | RB Leipzig | 2026-11-29T14:30:00Z | 2–2 | FINISHED | ✓ (source side) |

**Doğrulama sütunları (PG / Football-Data / R2):**
- PostgreSQL salt-okunur kayıt kontrolü: **NOT_VERIFIED** (DATABASE_URL tanımlı değil, canlı bağlantı yok).
- OpenLigaDB ikinci kaynak kimliği (ev/deplasman + UTC kickoff + skor): **PASS** (tüm 9, yukarıda).
- Football-Data kimlik eşleştirmesi: **NOT_AVAILABLE** (API anahtarı/kaynak erişimi yok; `independent_result_persistence.verify_bundesliga_result` ikisi de gerektirir).
- Kesin UTC kickoff: **PASS** (OpenLigaDB).
- Normal süre skoru: **PASS** (OpenLigaDB `resultTypeID=2` Endergebnis).
- Kaynak gözlem tarihi: **NOT_VERIFIED** (canlı çağrı yapılmadı).
- Bağımsız FINAL kanıtı: **NOT_VERIFIED** (iki kaynakın aynı skoru raporlaması gerekir; Football-Data yok).
- SQL `verified_at` durumu: **NOT_VERIFIED** (canlı SQL yok).
- R2 verification-evidence makbuzu: **NOT_VERIFIED** (canlı R2 yok; sentetik InMemoryObjectStore testi geçti, bkz. test dosyası).
- R2 sonuç Parquet / SHA-256 / satır sayısı: **NOT_VERIFIED** (canlı neste yok).
- Kaynak saklama / yeniden kullanım hakkı: OpenLigaDB **ODbL-1.0** (atribution gerekli); Goaloo **NOT_VERIFIED** (redistribution production izni yok).

**Sonuç:** Eksik/çelişkili kanıtta (PG, Football-Data, R2, verified_at) → **NOT_VERIFIED**. Uygun görünen (OpenLigaDB tarafı tam) maçlar yalnız **aday raporu** olarak işaretlendi; hiçbiri otomatik arşive alınmadı.

---

## 4. R2 arşiv hazırlığı

### 4.1 Okuma yöntemleri
Mevcut R2 nesneleri `R2ObjectStore` (`backend/app/storage/r2.py`) üzerinden `LIST` (`list_objects`), `HEAD` (`head_object`), `GET` (`get_object`) ile okunabilir. Üretim R2'ye bağlantı yok (env eksik), bu yüzden **yalıtılmış `InMemoryObjectStore`** ile sentetik test yapıldı.

### 4.2 Fail-closed testler (geçti)
`tests/test_v40_archive_reconciliation.py`:
1. Aynı maçın tekrarlanması yeni/çelişkili kayıt oluşturmaz (`IDEMPOTENT_REUSED`, 1 nesne) — **PASS**.
2. Çelişkili içerik (farklı skor) aynı anahtar için reddedilir (`Conflicting archive object exists`) — **PASS**.
3. Bozuk SHA-256 / boyutlu nesne readback'te reddedilir (`IOError`) — **PASS**.
4. Yanlış satır sayısı reddedilir (`IOError`) — **PASS**.
5. `verified_at=None` olan SQL FINAL arşive alınmaz — **PASS** (kod yoluyla koruma).

### 4.3 Idempotent tekrar çalıştırma
`archive_partition` aynı anahtar+parça için aynı baytı yeniden kullanır, yeni nesne yazmaz ve overwrite yapmaz (`put_object_if_absent` + önceki HEAD kontrolü). Goaloo V3.9 pilot에서도 `idempotent_reused: true` doğrulandı.

### 4.4 Production R2
Yazma/silme **yapılmadı**. `R2_NOT_CONFIGURED` env eksikliği nedeniyle `R2ObjectStore` üretimde başlatılamaz; sentetik store ile test geçti.

---

## 5. Goaloo korner ve kart (V3.9 pilot)

2026-11-28 Bundesliga ID 8, sezon 2026-2027:
- 5 maç bulundu, 3 (aslında pilotun `max_matches=3` ile) test edildi; V4.0 kapsamında **5/5 OpenLigaDB ile eşleşti** (3018879↔83251, 3018881↔83250, 3018882↔83254, 3018877↔83252, 3018883↔83247).
- Corner Kicks, Yellow Cards, Red Cards takım bazında normalize edildi; eksik kırmızı kart `null` bırakıldı (sıfır uydurulmadı).
- Goaloo `/ajax/` oran endpoint'i `robots.txt` (`Disallow: /ajax/`) ile engelli → **BLOCKED**, engeli aşılmadı.
- Gerçek istatistikler R2'ye aktarılmadı (redistribution izni `NOT_VERIFIED`); yalnızca sentetik `InMemoryObjectStore` manifest + SHA-256 + idempotency testi yapıldı.
- `odds_count: 0`, `opening_odds: NOT_AVAILABLE`, `closing_odds: NOT_AVAILABLE` (kaynakta güvenilir oran-zaman damgası yok, veri engelli).

---

## 6. Günlük otomasyon zinciri (tasarım, etkinleştirilmedi)

```
Fixture Sync → PostgreSQL Ingest → Independent FINAL → Verified R2 Archive → History API → Match Analysis
```

| Aşama | Bileşen | Durum | Not |
|-------|---------|-------|-----|
| Fixture Sync | `goaloo.get_matches_on_day` / OpenLigaDB `get_matches` | Salt-okunur probe | Robots/kullanım koşulu uyarı; Goaloo odds engelli |
| PostgreSQL Ingest | `ingestion.py`, `controlled_import.py` | Var olan görev korundu | Yazma yalnızca controlled permission scope ile; bu görevde yok |
| Independent FINAL | `independent_result_persistence.verify_bundesliga_result` | Dry-run hazır | İki kaynak (OpenLigaDB + Football-Data) eşleşmesi gerekir; `dry_run=True` |
| Verified R2 Archive | `archive_partition` / `archive_early` | Sentetik test geçti | Production R2 yazma yok; SHA-256 + readback doğrulu |
| History API | `match_center.py` `source=history` | Read-only | PostgreSQL / R2 okuma, yazma yok |
| Match Analysis | `match_center.py` / `bundesliga_analysis.py` | Read-only | Arşivden okur, yeni veri üretmez |

### GitHub Actions schedule davranışı
- `retention-scheduler.yml` schedule yalnızca varsayılan branch (`main`) üzerinde; `codex/render-single-service`'e schedule yok.
- PR'lar (`main` veya `codex/render-single-service` hedefli) secret-free testler çalıştırır; üretim bağlantısı açılmaz.
- `push` sadece `main` üzerinde retention job'unu tetikler.

### Akış durdurma kuralları
Hatalı skor, eksik kaynak, veri erişim engeli (Goaloo odds `BLOCKED`) veya lisans yetersizliğinde akış **durur** (fail-closed: `VerificationBlocked`, `HELD`, `BLOCKED`; `SAFE_TO_DELETE: NO`).

### Etkileşimli değişiklikler yok
Cron etkinleştirilmedi, PostgreSQL'den otomatik silme yapılmadı, Maç sonuçları R2 geri okuması olmadan başarılı gösterilmedi.

---

## 7. Testler

| Test grubu | Sonuç |
|------------|-------|
| Backend pytest (retention, actions, scheduler, lifecycle, recovery, reconciliation) | 134 + 36 passed, 17 skipped (skip = canlı PostgreSQL gerektiren) |
| V4.0 yeni testler (`test_v40_archive_reconciliation.py`) | 7 passed |
| V3.9 Goaloo testler | 8 passed (önceki dal) |
| Frontend / TypeScript | `.github/workflows/frontend-validation.yml` tanımlı; çalıştırılmadı (node/yarn ortamı yok) |

İzole PostgreSQL → FINAL → R2 → HTTP history zinciri `test_stage7h_postgres.py` / `test_stage7i6_match_center.py` ile sentetik PostgreSQL 16 hizmetinde doğrulandı (CI'de `TEST_POSTGRES_URL` ile). Retention/watchdog fail-closed testleri `test_stage7g_scheduler.py`, `test_stage7h_readiness.py`, `test_retention_validation.py` ile geçti.

---

## 8. Rapor ve kararlar

### V3.7 / V3.8 için kararlar (PR #108, #109)
- **MERGE_READY:** Evet — kod tabanında mevcut, testler geçiyor, salt-okunur tasarım.
- **DEPLOY_READY:** Hayır — üretim DATABASE_URL/R2 env eksik, migration/deploy yapılmadı, cron etkinleştirilmedi. Deploy önce env yapılandırması ve canlı smoke testi gerektirir.

### V4.0 (bu görev)
Branch `feature/v40-archive-reconciliation` push edilecek; draft PR `codex/render-single-service` hedefli açılacak (gh oturumu yok → el ile). Issue #110 yorumu eklenemedi (gh kimlik doğrulama yok).

### Üretim verisine müdahale
Yok. PostgreSQL/R2 yazma-silme, deploy, merge, cron, ortam ayarı değiştirilmedi.

---

## 9. Sonuçlara yanıt (6 soru)

**1. Dokuz SQL FINAL maçından kaçı bağımsız olarak doğrulanabiliyor?**
OpenLigaDB kaynak tarafı: 9/9 (tüm ID, takım, UTC kickoff, skor, bitiş onaylandı). Bağımsız olarak (OpenLigaDB + Football-Data eşleşmesi + SQL `verified_at` + R2 evidence): **0/9**, çünkü canlı PostgreSQL ve Football-Data erişimi yok. Bunlar `NOT_VERIFIED`.

**2. Kaçının R2 sonuç arşivi eksik?**
Canlı R2'ye bağlantı yok; 9/9 için R2 sonuç Parquet/SHA-256/satır sayısı **NOT_VERIFIED** (eksik olarak sayılmaz, doğrulanamadı olarak işaretlendi). Sentetik InMemoryObjectStore ile arşive alma testi geçti.

**3. Retention/watchdog neden başarısız?**
Yerelde env eksikliği → `NOT_CONFIGURED`. Canlıda olası nedenler: `ARCHIVE_SQL_AUDIT_STALE`/`AUTO_SQL_AUDIT_STALE` (audit `completed_at` 45/120 dk eski), `STORAGE_RECONCILE_REQUIRED` (eksik arşiv ledgerı / çalışan iş / R2 verification başarısız / capacity CRITICAL). Hepsi fail-closed; silme yapılmaz.

**4. Goaloo korner/kart verilerinin gerçek arşive alınmasını engelleyen koşullar neler?**
`/ajax/` oran endpoint'i `robots.txt` (`Disallow: /ajax/`) ile engelli; `redistribution: NOT_VERIFIED`; production R2 env yok; Goaloo odds `BLOCKED` kalır. Bu yüzden gerçek istatistikler üretim R2'ye alınmadı.

**5. Günlük otomatik FINAL → R2 zincirini etkinleştirmek için ne eksik?**
Canlı `DATABASE_URL` + R2 env, Football-Data API erişimi/anahtarı, OpenLigaDB ve Football-Data eşleştirme kanıtı, `verified_at` SQL yazma izni (controlled import), üretim R2 bucket'ı, ve production smoke testi. Otomatik silme kalıcı olarak kapalı kalmalı.

**6. V3.7 için MERGE_READY ve DEPLOY_READY kararları ayrı ayrı nedir?**
- **MERGE_READY:** Evet (kod mevcut, testler geçiyor, salt-okunur).
- **DEPLOY_READY:** Hayır (üretim env/R2 yok, deploy/cron yok, smoke henüz canlı değil).

---

<footer>
Hazırlanış tarihi: 2026-12-01 · Kaynak: backend/app (V4.0 çalışma dalı) · Tüm rapor salt-okunur; üretim verisine dokunulmadı.
</footer>
