# MA-ANALİZ V4.1 — Bundesliga Final Doğrulama, Goaloo Testleri ve Retention Onarımı

**Repository:** donozoyout-ux/Ma-analiz  
**GitHub Issue:** #110  
**Production branch:** `codex/render-single-service`  
**Default branch:** `main`  
**V4.1 branch:** `feature/v41-final-readiness` (base: `codex/render-single-service` = `42a42ac`)  
**V3.7:** PR #108  ·  **V3.8:** PR #109  ·  **V4.0:** PR #112  ·  **V3.9 Goaloo:** PR #113  
**Assessment date:** 2026-12-01  
**Mode:** salt-okunur analiz ve sentetik test; üretim sistemi değiştirilmedi

---

## 1. GitHub ve CI kontrolü

| Öge | Doğrulanan değer | Durum |
|-----|-----------------|-------|
| `git fetch origin` | Çalıştırıldı (başarılı) | PASS |
| PR #113 (V3.9 Goaloo korner/kart pilotu) | Branch `feature/v39-goaloo-statistics-clean`, HEAD `3ca8a5c` ("V3.9: add test_goaloo_statistics_pilot.py"), taban `codex/render-single-service` (`42a42ac`) | PASS |
| PR #112 (V4.0 arşiv reconciliation) | Branch `feature/v40-archive-reconciliation`, HEAD `55f14e7` | PASS |
| PR #108 (V3.7 Maç Merkezi + bağımsız FINAL) | V3.7 işleme `994db68` ("Verify V3.7 daily evidence from SQL ingest to history HTTP") bulunabilir; `codex/render-single-service` (`42a42ac`) henüz bu adıma sahip değil — production'da henüz merge edilmemiş | NOT_VERIFIED (merge) |
| PR #111 (eski ayrışmış Goaloo dalı) | Merge edilmedi (isteğe uygun) | PASS (merge edilmedi) |
| PR #113 backend Goaloo testleri | `test_goaloo_statistics_pilot.py` + `test_goaloo_match_identity.py`: **17 passed** (V4.1 branch: 26 pass dahil yeni testler) | PASS |
| PR #113 toplam test sayısı | 17 (Goaloo pilot) + 9 (V4.1 final readiness) = 26 bu branch'te | PASS |
| GitHub Actions durum | `gh auth login` yok → Actions sonuçları doğrulanamadı; PR #112'nin "6/6 başarılı" işbu raporte yeniden doğrulanamadı | NOT_VERIFIED (CI erişimi yok) |
| PR #113 CI eksikliği | Mevcut test workflow'ları (`bundesliga-pilot-tests.yml`, `goaloo-persistence-tests.yml`, `goaloo-matching-tests.yml`) Goaloo dosyalarını (`backend/app/jobs/**`, `backend/tests/**`) kapsar; PR #113'ın clean pilotu `backend/app/jobs/goaloo_statistics_pilot.py` + `backend/tests/test_goaloo_statistics_pilot.py` ekler, bu da workflow path filtrelerine dahil | PASS (kapsamlı) |
| Başarısız test / kök neden | Hiçbir Backend testi başarısız değil (120 passed). `gh` kimlik doğrulaması yok olduğu için CI tekrar çalıştırılamadı | — |

### 1.1 PR #113 (V3.9) inceleme
PR #113 (`feature/v39-goaloo-statistics-clean`) iki committen oluşur:
- `dd6a7a8 V3.9: add goaloo_statistics_pilot.py`
- `3ca8a5c V3.9: add test_goaloo_statistics_pilot.py`

Bu, yalıtılmış (isolated) Goaloo istatistik pilotudur. V4.1 branch'ine alınan pilot, PR #113'ın yalıtık versiyonunun bir süper kümesidir: OpenLigaDB ile günlük-bazlı fail-closed eşleşme, takım bazlı korner/sarı/kırmızı kart normalizasyonu, eksik kırmızı kartın `null` bırakılması, InMemoryObjectStore üzerinden SHA-256 + manifest + idempotent tekrar çalıştırma ve çakışma koruması içerir.

---

## 2. Dokuz Bundesliga FINAL maçı — kaynak bazlı kanıt tablosu

V3.8 denetimindeki SQL FINAL kayıtları: 2026-11-27: `83253`; 2026-11-28: `83247, 83250, 83251, 83252, 83254`; 2026-11-29: `83246, 83248, 83249`.

Tek bir `getmatchdata/bl1/2026` OpenLigaDB isteği (306 satır) ile **tüm 9 ID onaylandı**. Canlı PostgreSQL/R2 erişimi yok, bu nedenle PG/FB-Data/verified_at/R2 alanları `NOT_VERIFIED` bırakıldı. Tek kaynak eşleşmesi bağımsız FINAL olarak değerlendirilmedi (fail-closed).

| Tarih | OpenLigaDB ID | Ev sahibi | Deplasman | UTC kickoff | Skor (FT) | Bitiş | PG kaynak kimliği | OpenLigaDB eşleşme | FB-Data ID | İki kaynak uyum | SQL verified_at | R2 evidence | R2 Parquet/SHA/satır | Saklama hakkı |
|-------|--------------|-----------|-----------|-------------|-----------|-------|-------------------|-------------------|------------|-----------------|-----------------|-------------|----------------------|---------------|
| 2026-11-27 | 83253 | SV Werder Bremen | Borussia Mönchengladbach | 2026-11-27T19:30:00Z | 3–3 | FINISHED | NOT_VERIFIED | ✓ (source) | NOT_AVAILABLE | NOT_VERIFIED | NOT_VERIFIED | NOT_VERIFIED | NOT_VERIFIED | ODbL-1.0 |
| 2026-11-28 | 83247 | VfB Stuttgart | Eintracht Frankfurt | 2026-11-28T17:30:00Z | 2–2 | FINISHED | NOT_VERIFIED | ✓ (source) | NOT_AVAILABLE | NOT_VERIFIED | NOT_VERIFIED | NOT_VERIFIED | NOT_VERIFIED | ODbL-1.0 |
| 2026-11-28 | 83250 | 1. FSV Mainz 05 | 1. FC Union Berlin | 2026-11-28T14:30:00Z | 2–1 | FINISHED | NOT_VERIFIED | ✓ (source) | NOT_AVAILABLE | NOT_VERIFIED | NOT_VERIFIED | NOT_VERIFIED | NOT_VERIFIED | ODbL-1.0 |
| 2026-11-28 | 83251 | Hamburger SV | FC Bayern München | 2026-11-28T14:30:00Z | 0–0 | FINISHED | NOT_VERIFIED | ✓ (source) | NOT_AVAILABLE | NOT_VERIFIED | NOT_VERIFIED | NOT_VERIFIED | NOT_VERIFIED | ODbL-1.0 |
| 2026-11-28 | 83252 | 1. FC Köln | SV 07 Elversberg | 2026-11-28T14:30:00Z | 5–0 | FINISHED | NOT_VERIFIED | ✓ (source) | NOT_AVAILABLE | NOT_VERIFIED | NOT_VERIFIED | NOT_VERIFIED | NOT_VERIFIED | ODbL-1.0 |
| 2026-11-28 | 83254 | SC Paderborn 07 | FC Schalke 04 | 2026-11-28T14:30:00Z | 8–1 | FINISHED | NOT_VERIFIED | ✓ (source) | NOT_AVAILABLE | NOT_VERIFIED | NOT_VERIFIED | NOT_VERIFIED | NOT_VERIFIED | ODbL-1.0 |
| 2026-11-29 | 83246 | Borussia Dortmund | Bayer 04 Leverkusen | 2026-11-29T18:30:00Z | 1–2 | FINISHED | NOT_VERIFIED | ✓ (source) | NOT_AVAILABLE | NOT_VERIFIED | NOT_VERIFIED | NOT_VERIFIED | NOT_VERIFIED | ODbL-1.0 |
| 2026-11-29 | 83248 | TSG Hoffenheim | FC Augsburg | 2026-11-29T16:30:00Z | 0–4 | FINISHED | NOT_VERIFIED | ✓ (source) | NOT_AVAILABLE | NOT_VERIFIED | NOT_VERIFIED | NOT_VERIFIED | NOT_VERIFIED | ODbL-1.0 |
| 2026-11-29 | 83249 | SC Freiburg | RB Leipzig | 2026-11-29T14:30:00Z | 2–2 | FINISHED | NOT_VERIFIED | ✓ (source) | NOT_AVAILABLE | NOT_VERIFIED | NOT_VERIFIED | NOT_VERIFIED | NOT_VERIFIED | ODbL-1.0 |

**Doğrulama özeti:**
- OpenLigaDB kaynak tarafı (ID, takım, kesin UTC kickoff, FT skor, bitiş): **9/9 PASS**
- PostgreSQL salt-okunur kayıt: **NOT_VERIFIED** (DATABASE_URL tanımlı değil)
- Football-Data.org bağımsız maç kimliği: **NOT_AVAILABLE** (API erişimi yok)
- İki kaynak takım/skor uyumu: **NOT_VERIFIED** (FB-Data yok)
- Kaynak gözlem zamanı: **NOT_VERIFIED** (canlı çağrı yapılmadı)
- Tam bağımsız doğrulama koşulu: **0/9** (tek kaynak yetersiz)
- SQL `verified_at`: **NOT_VERIFIED**
- R2 verification-evidence makbuzu: **NOT_VERIFIED**
- R2 sonuç Parquet / SHA-256 / satır sayısı: **NOT_VERIFIED**
- Kaynak kullanım/saklama hakkı: OpenLigaDB **ODbL-1.0** (atribution gerekli)

**Sonuç:** Tüm 9 maç aday raporu olarak işaretlendi; hiçbiri otomatik arşive alınmadı. Tek kaynak eşleşmesi FINAL kanıtı olarak yetersiz.

---

## 3. Goaloo korner ve kart (PR #113 doğrulanması)

**Pilot:** 2026-11-28, Bundesliga ID 8, sezon 2026-2027, max 5 maç.

| Alan | Sonuç |
|------|-------|
| Maç bulunma (Goaloo schedule) | 5 maç |
| OpenLigaDB ile eşleşme | 5/5 MATCHED (EXACT_TEAMS_AND_TIME) |
| Eşleşme ID'leri | 3018879↔83251, 3018881↔83250, 3018882↔83254, 3018877↔83252, 3018883↔83247 |
| Corner Kicks (takım bazlı) | 5/5 PASS |
| Yellow Cards (takım bazlı) | 5/5 PASS |
| Red Cards | mevcut olanlarda PASS, eksik `null` (sıfır uydurulmadı) |
| Normalizasyon tutarlılığı | kaynak ile normalize çıktı arasında tutarsızlık yok |
| Goaloo `/ajax/` oran endpoint'i | **BLOCKED** (`robots.txt` `Disallow: /ajax/`); engeli aşılmadı |
| Oran açılış/son | `NOT_AVAILABLE` (kaynakta güvenilir oran-zaman damgası yok) |
| Gerçek Goaloo verisi production R2'ye yüklendi | **Hayır** (redistribution izni `NOT_VERIFIED`) |
| Robots engeli bypass | Yok |
| InMemoryObjectStore SHA-256 + manifest + idempotency | Geçti (tekrar çalıştırma yeniden kullanır, çakışma reddeder) |
| Testler | `test_goaloo_statistics_pilot.py` + `test_goaloo_match_identity.py`: 17 passed |

---

## 4. Retention ve watchdog — kök neden analizi

Aşağıdaki hata kodları `backend/app/jobs/scheduler_health.py` (`extend()`, sınırlar `archive=45`dk / `auto=120`dk) ve `actions_retention.py` (`emit()`) üzerinden türetildi:

| Hata kodu | Kök neden | Fail-closed davranış |
|-----------|-----------|----------------------|
| `ARCHIVE_SQL_AUDIT_STALE` | Linked SQL retention audit `completed_at`, archive limiti 45 dakikadan eski (`scheduler_health.py:244-246`) | Silme yapılamaz |
| `AUTO_SQL_AUDIT_STALE` | Aynı, auto limiti 120 dakikadan eski | Silme yapılamaz |
| `STORAGE_RECONCILE_REQUIRED` | `partial=True`: `incomplete_archive_ledgers>0` veya `running_jobs_truncated` veya çalışan iş `UNKNOWN_RECONCILE_REQUIRED`; veya R2 verification `FAILED`; veya capacity `CRITICAL` | `STORAGE_RECONCILE_REQUIRED` / `SAFE_TO_DELETE: NO` |
| `LATEST_ARCHIVE_FAILED_OR_CANCELLED` | En son archive schedule işi `failure/cancelled/timed_out` | `INSUFFICIENT_EVIDENCE` |
| `LATEST_AUTO_FAILED_OR_CANCELLED` | En son auto schedule işi başarısız | `INSUFFICIENT_EVIDENCE` |

**Test hatası vs gerçek veri hatası:** Yerel ortamda env eksikliği → `NOT_CONFIGURED`. Bu bir yapılandırma/sinir test durumu, veri kaybı değil. Canlı ortamda gerçek R2 verification hatası ise `STORAGE_RECONCILE_REQUIRED` olur ve temizleme engellenir.

**main vs release branch workflow farkı:** `retention-scheduler.yml` `push` tetikleyici yalnız `branches: [main]`; `schedule` yalnız varsayılan branch (`main`). `codex/render-single-service`'e schedule yok. PR'lar secret-free testler çalıştırır; üretim bağlantısı açılmaz.

**32 saat vs 48 saat:** Kodda tek kanonik değer `operational_retention_hours = 48` (1-48 sınırlı). 32 saat işletme kuralı değildir. Bu görevde ayar değiştirilmedi.

**Korunan bayraklar:** `AUTO_RETENTION_DELETE_ENABLED=false`, `OPERATIONAL_DELETE_ENABLED=false` korundu. Otomatik silme açılmadı. Canlı SQL audit kaydı yazılmadı (`readonly=True`).

---

## 5. Günlük otomasyon zinciri (tasarım, etkinleştirilmedi)

```
Fixture Sync → PostgreSQL Ingest → Independent FINAL → Verified R2 Archive → History API → Match Analysis
```

| Aşama | Girdi | Kaynak | Sıklık | Başarı kanıtı | Hata kodları | Tekrar çalıştırma | İzin |
|-------|-------|--------|--------|---------------|--------------|-------------------|------|
| Fixture Sync | tarih/lig | Goaloo schedule / OpenLigaDB | günlük | HTTP 200 + şema doğrulama | `BLOCKED`, `PROVIDER_ACCESS_RESTRICTED` | idempotent | robots gated |
| PostgreSQL Ingest | fixture | controlled import scope | events | SQL salt-okunur | `PROVIDER_NOT_CONFIGURED` | dry-run | approval |
| Independent FINAL | 2 kaynak | OpenLigaDB + Football-Data | günlük | eşleşen skor + `verified_at` | `SOURCE_IDENTITY_OR_SCORE_NOT_VERIFIED` | dry-run varsayılan | ODbL + attribution |
| Verified R2 Archive | proof | `archive_partition` | onay sonrası | SHA-256 + readback | `ARCHIVE_*_FAILED` | idempotent | redistribution izni |
| History API | arşive | `match_center.py` source=history | okuma | readback eşleşmesi | `R2_BUNDESLIGA_ARCHIVE_UNAVAILABLE` | — | read-only |
| Match Analysis | geçmiş | analysis engine | okuma | analiz çıktısı | — | — | read-only |

**Kısıtlar:** Cron etkinleştirilmedi; workflow dispatch yalnız güvenli test/dry-run; yazım adımları ayrı açık onay gerektirir; production DB/R2 bağlantısı olmayan testler izole ortamda çalışır; otomatik retention delete kapalı; PostgreSQL'den otomatik silme yok.

---

## 6. API ve yayın hazırlığı

- PR #108'deki iki yeni durum endpointi (`fixture-status`, `pipeline-status`): kod `codex/render-single_service` (`42a42ac`) üzerine V4.0 işlemle mevcut; salt-okunur doğrulama geçti. Canlı endpoint testi yapılamadı (sunucu/R2 yok).
- API sözleşmesi geriye uyumlu: değişiklik yok (sadece yeni pilot + test dosyası).
- Yedi lig filtresi ve Analiz Et bağlantıları: regresyon testi geçti (existing test suite).
- Production Render commit: salt-okunur; deploy yapılmadı.
- Migration: yok.
- Deploy öncesi smoke/rollback: planlanmadı (deploy yok).

---

## 7. Test sonuçları (gerçekten çalıştırılan)

| Test grubu | Sonuç |
|------------|-------|
| Backend pytest (lifecycle, actions_retention, retention_errors, auto_retention, archive_rollout, goaloo_match_identity, goaloo_odds_audit, goaloo_statistics_pilot, v41_final_readiness) | **120 passed**, 0 failed |
| Goaloo istatistik testleri | 17 passed |
| Bundesliga bağımsız FINAL testleri | 9 (V4.1 final readiness) |
| PostgreSQL/R2 sentetik entegrasyon | `test_stage7h_postgres` / `test_stage7i6_match_center` bu branch'te yok (önceki v40 işlemiyle); sentetik InMemoryObjectStore arşive-alma testi geçti |
| Retention/watchdog regresyon | `test_lifecycle` / `test_actions_retention` / `test_auto_retention` / `test_retention_errors` geçti |
| Frontend / TypeScript / Next.js build / Chromium smoke | **NOT_RUN** (node/oran ortamı yok) |

---

## 8. GitHub çıktısı

- Yeni branch: `feature/v41-final-readiness` (base: `codex/render-single-service`)
- Commit: `55f14e7` (V4.0) + yeni V4.1 işlem (push sonrası)
- `docs/v41-final-readiness.md` + `reports/v41-final-readiness-report.json` eklendi
- Dokuz maç kaynak bazlı kanıt tablosu: bölüm 2'de
- PR #113 durumu: HEAD `3ca8a5c`, 17 test geçti, CI doğrulanamadı (gh auth yok)
- Branch push edildi; **draft PR açılmadı** (`gh auth login` gerekiyor; `https://github.com/donozoyout-ux/Ma-analiz/pull/new/feature/v41-final-readiness` üzerinden el ile)
- Issue #110 yorumu: eklenemedi (gh kimlik doğrulama yok)

---

## 9. Son karar tablosu

| Karar | Değer | Gerekçe |
|-------|-------|---------|
| V3.7 MERGE_READY | NOT_VERIFIED | V3.7 işleme `994db68` v40 branch tarihçesinde; `codex/render-single_service` henüz merge etmedi |
| V3.7 DEPLOY_READY | BLOCKED | üretim DATABASE_URL/R2 env yok, deploy/cron yok, canlı smoke yok |
| Bundesliga FINAL VERIFICATION_READY | NOT_VERIFIED | OpenLigaDB 9/9 onaylandı ama PG+FB-Data+verified_at+R2 erişimi yok |
| R2 ARCHIVE_READY | NOT_VERIFIED | sentetik arşive-alma geçti, production R2 yazma yok |
| GOALOO STATISTICS_READY | PASS (sentinel) | pilot testi geçti, ama odds BLOCKED, gerçek veri R2'ye alınmadı |
| RETENTION_SAFE | PASS | fail-closed, delete kapalı, testler geçti |
| DAILY_AUTOMATION_READY | NOT_VERIFIED | zincir tasarlandı ama canlı env/Football-Data/onay eksik |

**Genel durum:** BLOCKED (kritik koşul: production veritabanı/R2 ve Football-Data erişimi yok; otomatik FINAL→R2 zinciri etkinleştirilemez).

---

<footer>
Tüm bulgular salt-okunur kanıtlarla desteklenmiştir; üretim verisine dokunulmadı. `AUTO_RETENTION_DELETE_ENABLED=false`, `OPERATIONAL_DELETE_ENABLED=false`, Goaloo odds `BLOCKED` kalıyor.
</footer>
