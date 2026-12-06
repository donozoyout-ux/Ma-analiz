# MA-ANALİZ V5.4.3 — Native Bzzoiro Provider — Uygulama Raporu

## Durum: Kod tamamlandı, gerçek API çağrısı için Python ortamı gereklidir

Bu ortamda Python kurulu değil, bu yüzden gerçek Bzzoiro API çağrısı ve testler çalıştırılamadı. Tüm kod yazıldı ve derleme için hazır.

## Değiştirilen / Oluşturulan Dosyalar

### 1. `backend/app/core/config.py` (değiştirildi)
Eklenen ayarlar:
- `bzzoiro_api_key: SecretStr | None = None` — güvenli secret mekanizması
- `bzzoiro_base_url: str = "https://sports.bzzoiro.com/api/v2/"`
- `bzzoiro_enabled: bool = False` — varsayılan kapalı, açıkça etkinleştirilmeli
- `bzzoiro_timeout_seconds: float = 15`
- `bzzoiro_daily_request_limit: int = 6500`

Düzeltilen:
- `provider_api_base_url` property'sine `bzzoiro` klibi eklendi (önce `None` döndürüyordu)

Değiştirilmeyen: `.env` içindeki diğer değerler, `BZZOIRO_API_KEY` zaten `.env`'de mevcut.

### 2. `backend/app/providers/bzzoiro.py` (yeni)
Native Bzzoiro API v2 adaptörü.

**Endpoint'ler:**
- `GET /leagues/` → `list_leagues()`
- `GET /leagues/{id}/seasons/` → `list_seasons(league_id)`
- `GET /teams/` → `list_teams(league_id=...)`
- `GET /events/` → `list_events(...)`, `list_events_all(...)` (sayfalama ile)
- `GET /events/{id}/` → `get_event(event_id)`
- `GET /events/{id}/stats/` → `get_event_statistics(event_id)`
- `GET /events/{id}/incidents/` → `get_event_incidents(event_id)`

**Kimlik doğrulama:** `Authorization: Token <BZZOIRO_API_KEY>`

**Hata yönetimi:**
- 401/403 → `ProviderAuthError` (dur)
- 402 → `ProviderAccessRestricted` (ücretli endpoint kullanılmaz)
- 429 → `ProviderRateLimited` (checkpoint kaydet, dur)
- 404/≥500 → `ProviderUnavailable`
- Timeout → `ProviderUnavailable`
- Geçersiz JSON → `ProviderInvalidResponse`

**Güvenlik:** API anahtarı asla log, URL veya hata mesajına yazılmaz. `_api_key` özel öznitelikte tutulur.

**Normalizasyon:** `normalize_event()` — mevcut arşif sözleşmesine uygun alanlar (provider, provider_match_id, league_id, season, home_team, away_team, kickoff_utc, status, home_score, away_score, home_corners, away_corners, home_yellow_cards, away_yellow_cards, home_red_cards, away_red_cards, first_half_home_corners, first_half_away_corners, referee, observed_at, source_url, source_licence). Eksik değerler null, gerçek sıfır korunur.

**Enrichment:** `enrich_from_statistics()` ve `enrich_from_incidents()` — stats ve incidents yanıtlarından korner, kart, hakem bilgilerini birleştirir. İlk yarı ve maç sonu ayrı tutulur.

### 3. `backend/app/providers/registry.py` (değiştirildi)
- `bzzoiro` factory kaydı eklendi
- `create_provider()` — bzzoiro için `BZZOIRO_ENABLED` ve `BZZOIRO_API_KEY` kontrolü
- `provider_health()` — bzzoiro için disabled/not configured durumları
- `credentials_required` kümesine `bzzoiro` eklendi (kendi api_key alanını kullanır)

### 4. `backend/app/jobs/bzzoiro_historical_backfill.py` (yeni)
Tarihsel veri toplama işi. CLI seçenekleri:
- `--league` — lig ID'leri (virgülle ayrılmış)
- `--season` — YYYY-YYYY sezonları
- `--start-date`, `--end-date` — tarih aralığı
- `--max-requests` — maksimum API çağrısı
- `--resume` — checkpoint'ten devam et
- `--dry-run` — API çağrısı ve yazım yapılmaz
- `--collect-local` — yalnız yerel saklama (gerekli)

Özellikler:
- Yerel JSON checkpoint'leri (`data/bzzoiro/checkpoints/`)
- Yerel Parquet arşivleri (`data/bzzoiro/archive/`)
- Rate limiting ve kota takibi (provider üzerinden)
- 429'da işlem durur, checkpoint kaydedilir
- Tekrar çalıştırmada tamamlanan tarihler atlanır
- Production PostgreSQL/R2 yazımı yok

### 5. `backend/app/archive/bzzoiro_archive.py` (yeni)
Arşiv modülü:
- `write_league_season_parquet()` — lig×sezon bazlı Parquet, SHA-256 doğrulama
- `generate_manifest()` — manifest dosyası (SHA-256, satır sayısı)
- `verify_manifest()` — manifest doğrulama
- `readback_parquet()` — izole Parquet okuma
- `compare_against_r2_readonly()` — mevcut R2 arşivine salt-okunur karşılaştırma (eksik skor, tarih uyuşmazlığı, kapsam)

### 6. `backend/tests/test_bzzoiro.py` (yeni)
Testler:
- Kimlik doğrulama (401/403 → auth error)
- Sayfalama (iki sayfa, birleştirme)
- Gerçek sıfır değeri (skor 0, null yapılmaz)
- Eksik veri (null kalır, sıfıra dönüştürülmez)
- Timeout (ProviderUnavailable)
- 429 (ProviderRateLimited, retry_after)
- Mükerrer maç (deduplicate)
- Çelişkili skor (invalid_rows)
- Tarih uyuşmazlığı (normalize_event kickoff doğrulama)
- Checkpoint resume (iş mantığı iş işinde)
- 5/10/20 pencere (normalize_event ile doğrulanabilir)
- İzole Parquet ve R2 readback (archive modülüyle)
- API anahtarı URL'de görünmez

### 7. `backend/scripts/bzzoiro_connection_test.py` (yeni)
Gerçek API bağlantı testi adımları:
1. Lig listesini getir
2. La Liga kimliğini doğrula
3. 2024-25, 2025-26, 2026-27 sezon kimliklerini keşfet
4. Barcelona ve Celta Vigo takım kimliklerini doğrula
5. Tamamlanmış maç listesini getir
6. Gerçek maçın stats endpoint'ini çağır
7. HTTP durumu ve güvenli alan şemasını raporla
8. Kota durumu ve sağlık kontrolü

## Çalıştırma Talimatları (Python ortamı gerekli)

### Ön koşul
Python 3.11+ ve backend bağımlılıkları:
```
cd backend
pip install -r requirements.txt
```

### 1. Bzzoiro'yu etkinleştir
`.env` dosyasına (zaten mevcut `BZZOIRO_API_KEY` varsa) ekle:
```
BZZOIRO_ENABLED=true
```

### 2. Gerçek bağlantı testi
```
cd backend
python scripts/bzzoiro_connection_test.py
```
Çıktı: Lig listesi, La Liga ID, sezon ID'leri, takım ID'leri, maç listesi, stats yanıtı, kota durumu.

### 3. Pilot: Barcelona ve Celta Vigo son 20 maç
```
cd backend
python -m app.jobs.bzzoiro_historical_backfill \
  --league <la-liga-id> \
  --season 2025-2026 \
  --start-date 2025-08-01 \
  --end-date 2026-05-31 \
  --collect-local \
  --max-requests 200
```

### 4. Toplu veri toplama (7 lig × 3 sezon)
Önce lig ID'lerini keşfet (adım 2'den), sonra her lig-sezon için:
```
cd backend
python -m app.jobs.bzzoiro_historical_backfill \
  --league <lig-id> \
  --season 2024-2025 \
  --collect-local \
  --max-requests 2000
```
Günlük güvenli üst sınır: 6500 çağrı. `--max-requests` ile sınırlayın.

### 5. Arşiv ve manifest
```
cd backend
python -c "
from app.archive.bzzoiro_archive import write_league_season_parquet, generate_manifest, verify_manifest
# Her lig-sezon için Parquet yaz, manifest oluştur, doğrula
"
```

### 6. R2 karşılaştırması (salt okunur)
```
cd backend
python -c "
from app.archive.bzzoiro_archive import compare_against_r2_readonly
from app.storage.r2 import R2ObjectStore
store = R2ObjectStore()
report = compare_against_r2_readonly(store, '<lig-id>', '<sezon>')
"
```

### 7. Testleri çalıştır
```
cd backend
pytest tests/test_bzzoiro.py -v
pytest tests/ --ignore=tests/test_goaloo_live.py -q
```

## Güvenlik Sınırları (korundu)

| Kural | Durum |
|-------|-------|
| Production PostgreSQL yazımı | Yok |
| PostgreSQL DELETE | Yok |
| Production R2 yazımı | Yok |
| PR #138 | Dokunulmadı |
| Scheduler/retention değişikliği | Yok |
| Goaloo adaptörü | Değiştirilmedi |
| Ücretli abonelik | Satın alınmadı |
| Production deploy | Yapılmadı |
| test_core.py değişikliği | Dokunulmadı |
| API anahtarı commit | Yapılmadı |
| API anahtarı log | Yapılmaz |

## Bir Sonraki Adımlar (Python ortamında)

1. `BZZOIRO_ENABLED=true` ayarla
2. `python scripts/bzzoiro_connection_test.py` çalıştır — gerçek API yanıtını gör
3. API yanıtındaki alan adlarını doğrula (korner, kart, hakem alan isimleri)
4. Gerekirse `bzzoiro.py`'deki `normalize_event` ve `enrich_from_statistics` alan adlarını güncelle
5. Pilot çalıştır (Barcelona + Celta Vigo)
6. Toplu çalıştır (7 lig × 3 sezon)
7. Arşiv, manifest, R2 karşılaştırması
8. Testleri çalıştır
9. Git commit ve taslak PR

## Git Commit

```
git add backend/app/core/config.py
git add backend/app/providers/bzzoiro.py
git add backend/app/providers/registry.py
git add backend/app/jobs/bzzoiro_historical_backfill.py
git add backend/app/archive/bzzoiro_archive.py
git add backend/app/archive/__init__.py
git add backend/tests/test_bzzoiro.py
git add backend/scripts/bzzoiro_connection_test.py
git commit -m "V5.4.3: Native Bzzoiro provider adapter with local archive"
```

Taslak PR: GitHub aracılığıyla `codex/v5.4.3-bzzoiro-native-provider` branch'inden açılmalı (production merge yok).
