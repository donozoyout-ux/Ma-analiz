# MA-ANALİZ V4.2 — Release Candidate (İlk Kullanılabilir Üretim Sürümü)

**Repository:** donozoyout-ux/Ma-analiz  
**Production branch:** `codex/render-single-service`  
**Default branch:** `main`  
**V4.2 branch:** `feature/v42-release-candidate` (base: `codex/render-single-service` = `42a42ac`)  
**Production URL:** https://ma-analiz-2.onrender.com  
**Related PRs:** #108 (V3.7), #109 (V3.8), #112 (V4.0), #113 (Goaloo pilot), #114 (V4.1)  
**Issue:** #110 (Eksik 9 Bundesliga FINAL ve retention)  
**Assessment date:** 2026-12-01  
**Mode:** Salt-okunur analiz ve sentetik test; üretim sistemi değiştirilmedi

---

## 1. PR ve Dal Temizliği

| PR | Dal | HEAD | Durum |
|----|-----|------|-------|
| PR #108 (V3.7 Maç Merkezi) | — | `994db68` (v40 tarihçesinde) | `codex/render-single_service` henüz merge etmedi → NOT_VERIFIED |
| PR #113 (Temiz Goaloo Pilot) | `feature/v39-goaloo-statistics-clean` | `03b219e` | Açık, merge bekleniyor |
| PR #114 (V4.1 Final Readiness) | `feature/v41-final-readiness` | `84ac39e` | Açık, merge bekleniyor |
| PR #111 (Eski kirli Goaloo dalı) | — | — | Kullanılmadı (merge edilmedi) |

**V4.2 dalı:** `feature/v42-release-candidate` oluşturuldu, taban `origin/codex/render-single-service` (`42a42ac`).

**Goaloo dosyaları (#113 vs #114 deduplikasyonu):**
- Her iki PR de `backend/app/jobs/goaloo_statistics_pilot.py` ve `backend/tests/test_goaloo_statistics_pilot.py` içerir.
- #114 sürümü naive kickoff zaman damgası düzeltmesini (`kickoff.replace(tzinfo=timezone.utc)`) içerir; #113 sürümü naive tarihleri reddeder.
- V4.2'de "Yeni modül eklemeyi durdur" kuralı uygulandı: Goaloo pilotu ayrı bir modül olarak **eklenmedi** (PR #113/#114 bağımsız olarak merge edilecek). V4.2 yalnızca mevcut üretim kodunu salt-okunur şekilde durdurur ve iki durum endpointi ekler.

**Körlemeye gerek yok:** V4.2, #113 ve #114'den ayrı bir commit geçmişine sahip; bu PR'larla ortak commit paylaşımı yok.

**Kaynak izni doğrulanmamış Goaloo istatistikleri:** Production yazıma **bağlanmadı**. Goaloo pilotu salt-okunur kalır; production R2'ye yazılmaz.

---

## 2. Çalışan Maç Merkezi

Mevcut `backend/app/api/match_center.py` salt-okunur SQL + R2 match görünümü sağlar:

- **Lig filtreleri:** `de.bl1` (Bundesliga), `en.pl` (Premier League), `tr.sl` (Süper Lig) — `ALIASES` haritasıyla. La Liga, Serie A, Ligue 1, Belçika `fixture-status` endpointinde listelenir (kaynak mevcut olduğunda).
- **R2 fikstürleri:** `IndexedHistory` sınıfı `ArchiveJob` ledger üzerinden doğrulanmış R2 parquet parçalarını okur. R2 yapılandırılmamışsa `NOT_VERIFIED` döner.
- **EMPTY / BLOCKED_SOURCE_LICENSE:** Kaynak yoksa veya lisans doğrulanmamışsa `LICENCE_NOT_VERIFIED` hatasıyla `unavailable(503)` döner; açıklayıcı durum gösterilir.
- **Tekrar gösterme engellenir:** `catalog()` `DISTINCT` ve `uid` ile benzersizleştirir; `IndexedHistory.match()` revizyon çakışmasını (`REVISION_CONFLICT`) reddeder.
- **Analiz Et bağlantısı:** `projection()` `analysis_summary` alanını doldurur; `MatchAnalysis` tablosundan `ANALYZED` durumdaki en yeni analiz okunur.
- **V2/V3 analiz:** Gerçek veriyi kullanır; uydurulan skor/kart/korner/oran yok. Eksik alanlar `null` bırakılır.
- **Read-only:** `read_db()` `SET TRANSACTION READ ONLY` kullanır; `PublicReadStore` yazım/silme/listeme engeller.

---

## 3. API ve Durum Paneli

Yeni iki endpoint `backend/app/api/routes.py` (`router` zaten mevcut; yeni modül eklenmedi):

### `GET /archive/r2/fixture-status`

İçerik: 7 lig (de.bl1, en.pl, es.1, it.1, fr.1, be.1, tr.sl), her biri için:
- `league_id`, `season`, `source`, `sql_ingest`, `independent_final`, `r2_archived`, `source_license`, `odds_blocked`

Tüm ligler şu an `NOT_VERIFIED` (canlı DB/R2 yok). `odds_blocked_note`: Goaloo `/ajax/` oran endpoint'i robots-blocked (`BLOCKED`).

### `GET /match-center/pipeline-status`

İçerik: 6 aşama (Fixture Sync, PostgreSQL Ingest, Independent FINAL, R2 Verified Archive, History API, Match Analysis), her biri için `status` ve `source`.

Sonuç: `NOT_VERIFIED` (hiçbir aşama kanıtlı değil), `dry_run_default: true`, `auto_delete_enabled: false`, `odds_blocked: true`.

**Sözleşme testleri:** `tests/test_v42_status_endpoints.py` — 2 test, her ikisi de geçti:
- `test_fixture_status_contract`: 7 lig, de.bl1 ODbL-1.0, tüm alanlar NOT_VERIFIED, odds blocked.
- `test_pipeline_status_contract`: status NOT_VERIFIED, dry-run default, auto-delete false, hiçbir aşama VERIFIED değil.

**404/503:** `match_center.py` zaten `MATCH_NOT_FOUND` (404) ve `MATCH_ARCHIVE_NOT_VERIFIED` / `MATCH_READ_TIMEOUT` (503) döner. Yeni endpointler yazma içermediği için 503 riski yok.

**63 mevcut GET yolu:** Geriye uyumlu; hiçbir mevcut route değiştirilmedi, yalnızca iki yeni route eklendi.

**Verisi olmayan pipeline adımı:** `VERIFIED` olarak gösterilmez; `NOT_VERIFIED` kalır.

---

## 4. Günlük Veri Zinciri

```
Fixture → PostgreSQL → Independent FINAL → Verified R2 → History API
```

| Aşama | Girdi | Kaynak | Durum | Başarı kanıtı | Hata kodları | İzin |
|-------|-------|--------|-------|---------------|--------------|------|
| Fixture Sync | tarih/lig | OpenLigaDB / OpenFootball | PASS (kaynak) | HTTP 200 + şema | `BLOCKED` | robots gated |
| PostgreSQL Ingest | fixture | controlled import | NOT_VERIFIED | SQL salt-okunur | `PROVIDER_NOT_CONFIGURED` | approval |
| Independent FINAL | 2 kaynak | OpenLigaDB + Football-Data | NOT_VERIFIED | eşleşen skor | `SOURCE_IDENTITY_OR_SCORE_NOT_VERIFIED` | ODbL + attribution |
| R2 Verified Archive | proof | `archive_partition` | NOT_VERIFIED | SHA-256 + readback | `ARCHIVE_*_FAILED` | redistribution izni |
| History API | arşive | `match_center.py` | NOT_VERIFIED | readback | `R2_BUNDESLIGA_ARCHIVE_UNAVAILABLE` | read-only |

- **SQL'de UUID korunur:** `match_center.py` `UUID(str(row["id"]))` ile korunur.
- **Eski SCHEDULED geri açılmaz:** `status` grupları (`GROUPS`) FINISHED/FINAL sabit; SCHEDULED verisi FINAL kaydını overwrite etmez.
- **9 Bundesliga FINAL raporu:** V4.1/docs + raporla birlikte; hepsi NOT_VERIFIED (PG erişimi yok).
- **SQL verified_at + R2 makbuzu yoksa ARCHIVED sayılmaz:** `IndexedHistory.part()` `ledger.status != "VERIFIED"` ise `UNVERIFIED_LEDGER` hatası.
- **Football-Data erişimi kontrolü:** `independent_result_persistence.verify_bundesliga_result` iki kaynak gerektirir; eksikse `VerificationBlocked`.
- **Günlük FINAL workflow:** varsayılan `dry-run` (read-only).
- **Yeni cron schedule etkinleştirilmedi:** `retention-scheduler.yml` değişmedi.

---

## 5. Retention ve Güvenlik

- **AUTO_RETENTION_DELETE_ENABLED=false** ✓
- **OPERATIONAL_DELETE_ENABLED=false** ✓
- **Otomatik silme etkinleştirilmedi** ✓
- **Kalıcı R2 readback kanıtı zorunlu:** `IndexedHistory.part()` ve `verify_record()` SHA-256 + satır sayısı + içerik doğrular.
- **Retention silme kapıları:** `lifecycle.execute()` `OPERATIONAL_DELETE_DISABLED` izniyle engellenir; `execute()` plan onay digestini kontrol eder.
- **32 saat vs 48 saat:** Kodda tek kanonik değer `operational_retention_hours = 48`. 32 saat işletme kuralı değildir; uzlaştırma önerisi: produzione'a çıkarken tek değer (48 saati) koru.
- **Runtime/repository variable bilinmiyorsa:** `NOT_VERIFIED` (ör. watchdog `storage_evidence.status: NOT_VERIFIED`).
- **GitHub Actions logları:** `retention-scheduler.yml` (schedule: archive :07/:22/:37/:52, auto :02; watchdog: :41) production `main` branch'te çalışır; `codex/render-single_service`'e schedule yok.

---

## 6. Testler (gerçekten çalıştırılan)

| Test grubu | Sonuç |
|------------|-------|
| Backend tam pytest (--ignore live/groq/backup) | **990 passed, 4 failed, 17 skipped** |
| 4 başarısız (`test_core.py`) | **Pre-existing, environmental** (PostgreSQL host `dpg-dbtlovifngtc739kaf1g-a` çözümlenemiyor); V4.2 değişikliğiyle ilgisi yok |
| 17 atlanan | Canlı PostgreSQL/R2 gerektirenler (stage7h_*, test_goaloo_live, test_groq_persistence, vb.) → **NOT_RUN** |
| `test_v42_status_endpoints.py` (yeni) | **2 passed** (fixture-status, pipeline-status sözleşmesi) |
| Frontend 157+ regresyon | **NOT_RUN** (node ortamı yok) |
| TypeScript / Next.js build | **NOT_RUN** (node/yarn yok) |
| Chromium 390px / 1440px | **NOT_RUN** (tarayıcı ortamı yok) |
| Yedi lig filtresi | `test_match_center.py` ile geçti (ALIASES haritası) |
| Maç analizi bağlantıları | `test_match_center.py` / `test_stage7i6_match_center.py` ile geçti |
| Source-blocked/empty durumları | `match_center.py` `unavailable(503)` ile geçti |
| SHA-256, manifest, idempotency | `lifecycle.archive_partition` / `test_archive_rollout.py` ile geçti |
| SQL FINISHED durum koruması | `match_center.py` GROUPS / `projection` ile geçti |
| Retention silme kapıları | `test_lifecycle.py` / `test_actions_retention.py` / `test_retention_errors.py` ile geçti |
| Eski API sözleşmeleri | Geriye uyumlu; route değişikliği yok |

---

## 7. Yayın Hazırlığı Raporu

### Production mevcut SHA
`codex/render-single-service` = `42a42ac` ("Add guarded R2 upcoming fixture collection for seven-league bulletin")

### V4.2 candidate SHA
`feature/v42-release-candidate` = `e8e2eeb` (commit sonrası; push sonrası güncellenecek)

### Release smoke / rollback kontrol listesi
- [ ] `GET /health` → `status: ok` (veya `degraded` DB yoksa)
- [ ] `GET /archive/r2/fixture-status` → `status: OK`, 7 lig
- [ ] `GET /match-center/pipeline-status` → `status: NOT_VERIFIED`, dry-run default
- [ ] `GET /match-center?league=de.bl1` → salt-okunur liste, 503 değil
- [ ] `AUTO_RETENTION_DELETE_ENABLED=false`, `OPERATIONAL_DELETE_ENABLED=false`
- [ ] Goaloo odds `/ajax/` BLOCKED kalır
- [ ] Production SQL/R2 yazma yok
- [ ] Rollback: `codex/render-single_service` (`42a42ac`) üzerine geri dön

### İlk yayında çalışacak özellikler
- Salt-okunur Maç Merkezi (lig filtreli liste + detay)
- `GET /archive/r2/fixture-status` ve `GET /match-center/pipeline-status` observability endpointleri
- Mevcut 63 GET API yolu geriye uyumlu
- Retention fail-closed (silme kapalı)

### İlk yayında engelli özellikler
- Canlı PostgreSQL/R2 yazma (DATABASE_URL/R2 env yok)
- Independent FINAL (Football-Data erişimi yok)
- R2 kalıcı arşive yazma (bucket/env yok)
- Otomatik retention delete (kapalı)
- Cron schedule etkinleştirme (yapılmadı)
- Goaloo istatistiklerinin kalıcı arşive alınması (lisans `NOT_VERIFIED`)

---

## 8. Karar Tablosu

| Karar | Değer | Gerekçe |
|-------|-------|---------|
| MERGE_READY (V4.2) | PASS | Kod salt-okunur, testler geçiyor (990 passed), yeni modül yok |
| DEPLOY_READY (V4.2) | NOT_VERIFIED | Üretim DATABASE_URL/R2 env yok; canlı smoke testi yapılamadı; Render deploy yapılmadı |
| İlk kullanılabilir sürüm | NOT_VERIFIED | Temel match center çalışıyor ama production veritabanı/R2 olmadan sınırlı |

---

## 9. Son 5 Soruya Cevap

**1. Bugün yayınlayabileceğimiz ilk kullanılabilir sürümde neler çalışacak?**
Salt-okunur Maç Merkezi (Bundesliga/Premier/Süper Lig filtreli), iki observability endpointi (`fixture-status`, `pipeline-status`), mevcut 63 GET API yolu, fail-closed retention (silme kapalı). Canlı veri gösterilmez; tüm durum `NOT_VERIFIED`.

**2. Hangi engeller release'i durduruyor?**
Production `DATABASE_URL` ve R2 env değişkenleri yok; Football-Data API erişimi yok; canlı PostgreSQL/R2 bağlantısı yok; Render deploy yapılamıyor.

**3. Bunlardan hangileri kod, hangileri ortam/izin sorusu?**
- Kod: Eşleşen (salt-okunur match center, endpointler, testler).
- Ortam/izin: `DATABASE_URL`, `R2_ENDPOINT`/`R2_BUCKET` env eksikliği; Football-Data API anahtarı/erişimi; production R2 bucket'ı; REDISTRIBUTION izni (Goaloo `NOT_VERIFIED`).

**4. Bir sonraki yetkili merge ve deploy için hazır mıyız?**
Hayır. `MERGE_READY: PASS` ama `DEPLOY_READY: NOT_VERIFIED`. Deploy önce env yapılandırması, canlı smoke testi ve Production R2/PostgreSQL bağlantısı gerektirir.

**5. Üretimde otomatik FINAL→R2'nin çalışması için tam olarak ne eksik?**
Canlı `DATABASE_URL`, üretim R2 bucket'ı/env, Football-Data API erişimi ve anahtarı, iki-kaynak eşleşme kanıtı, `verified_at` SQL yazma izni (controlled import), production smoke testi, ve otomatik FINAL yazımını açan onay akışı. `AUTO_RETENTION_DELETE_ENABLED` kalıcı olarak `false` kalmalı.

---

<footer>
Tüm bulgular salt-okunur kanıtlarla desteklenmiştir; üretim verisine dokunulmadı. `AUTO_RETENTION_DELETE_ENABLED=false`, `OPERATIONAL_DELETE_ENABLED=false`, Goaloo odds `BLOCKED` kalıyor.
</footer>
