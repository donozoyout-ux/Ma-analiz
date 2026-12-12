# V6 günlük veri API sözleşmesi

Temel yol `/api/v1/v6/daily`. Bütün rotalar salt okunur `GET` uçlarıdır. İşlemci ve web süreci ayrı çalışır. API, PostgreSQL’deki en son kaydedilmiş durumu gösterir. İstek sırasında spor sağlayıcısı veya R2 çağrısı yapılmaz. Fikstür ve operasyon uçları `V6_DAILY_READ_ENABLED=1` ile, doğrulanmış skor ve teknik alanların gösterimi ayrıca `V6_DAILY_FINAL_READ_ENABLED=1` ile açılır. Tarihler `Europe/Istanbul` takvimine, zaman damgaları ISO 8601 ve açık UTC farkına dayanır.

| Yol | Parametreler | Başarılı yanıt |
| --- | --- | --- |
| `GET /matches` | `day` varsayılan bugün, `days` 1–8, `limit` 1–400 (250), `offset` 0–10000 (0) | `day`, `days`, `timezone`, `coverage[]`, `matches[]`, `next_offset`, `final_publication_enabled` |
| `GET /operations` | Yok | `active_postgres_matches`, `pending_final_verifications`, `quarantined_matches`, `last_collection`, `last_active_ingest`, `last_final_verification`, `last_archive_run`, `last_r2_archive_at`, `quota`, `automation[]` |
| `GET /predictions` | `day` varsayılan bugün, `limit` 1–400 (250), `offset` 0–10000 (0) | `day`, `predictions[]`, `next_offset` |
| `GET /performance` | `days` 7, 30 veya 90 (7) | `days`, `from_day`, `through_day`, `timezone`, `models[]` |

## Maçlar ve kaynak kapsamı

`/matches` başlangıç günü dahil takvim aralığını sorgular. Geçmiş 90 gün ve gelecek 7 gün sorgulanabilir. Saklama politikasından dolayı eski tarihlerde aktif kayıt bulunmayabilir. Son sayfada `next_offset` değeri `null` olur.

```json
{
  "day": "2026-12-12",
  "days": 1,
  "timezone": "Europe/Istanbul",
  "final_publication_enabled": false,
  "coverage": [
    {"source": "bzzoiro", "league": "de.bl1", "licence": "BSD Data License 4.0", "status": "AVAILABLE", "counts": {"2026-12-12": 5}},
    {"source": "openligadb", "league": "tr.1", "status": "UNSUPPORTED_LEAGUE"}
  ],
  "matches": [
    {
      "id": "64-karakterli-kalici-mac-kimligi",
      "league": "de.bl1",
      "season": "2026-2027",
      "home_team": "Ev sahibi",
      "away_team": "Deplasman",
      "kickoff": "2026-12-12T17:30:00+03:00",
      "status": "SCHEDULED",
      "fixture_status": "SCHEDULED",
      "fixture_publication": "AVAILABLE",
      "final_status": "NOT_FINAL",
      "first_seen": "2026-12-12T06:00:00+03:00",
      "last_seen": "2026-12-12T09:00:00+03:00",
      "verified_at": null,
      "score": null,
      "half_time": null,
      "statistics": {
        "home_corners": null, "away_corners": null,
        "first_half_home_corners": null, "first_half_away_corners": null,
        "home_yellow_cards": null, "away_yellow_cards": null,
        "home_red_cards": null, "away_red_cards": null, "referee": null
      },
      "sources": [{"provider": "bzzoiro", "licence": "BSD Data License 4.0", "attribution": "BSD (Bzzoiro)"}]
    }
  ],
  "next_offset": null
}
```

- `fixture_status` kaynak tarafından bildirilen program veya maç oynandı bilgisini, `fixture_publication` ise `AVAILABLE` ya da `HELD_IDENTITY` durumunu verir. Arayüz bültende `AVAILABLE` fikstürleri kullanır. `final_status` değerleri `NOT_FINAL`, `PENDING_VERIFICATION`, `PUBLICATION_DISABLED`, `VERIFIED_FINAL` ve `QUARANTINED`. Final kapısı kapalıyken `score`, `half_time` ve teknik değerler `null` kalır.
- Maç durumları `SCHEDULED`, `LIVE`, `POSTPONED`, `CANCELLED`, `UNKNOWN`, `PENDING_FINAL`, `VERIFIED_FINAL` ve `QUARANTINED`. `score` ve `half_time` ev sahibi/deplasman sıralı çift veya `null`. Gözlenen sıfır `0`.
- Kaynak durumları `AVAILABLE`, `NO_MATCHES`, `WINDOW_NOT_FULLY_OBSERVED`, `UNSUPPORTED_LEAGUE`, `SEASON_COVERAGE_UNAVAILABLE`, `LICENSE_BLOCKED`, `SOURCE_NOT_CONFIGURED`, `ACCESS_DENIED`, `SOURCE_NOT_FOUND`, `RATE_LIMITED`, `RUN_QUOTA_EXHAUSTED`, `NETWORK_ERROR`, `SOURCE_HTTP_ERROR`, `SOURCE_SCHEMA_ERROR`, `SOURCE_TIME_BUDGET` ve `PAGINATION_LIMIT`. `NO_MATCHES` gözlenmiş kaynağın belirtilen aralıkta boş döndüğünü ifade eder. `counts` kaynak bazındadır. Toplam için `matches` kullanılır.
- `coverage: []` henüz kaydedilmiş bir kapsama raporu olmadığını ifade eder. Boş `matches` ile birlikte gösterilen kaynak durumları fikstürün boşluğunu açıklamak için kullanılmalıdır.
- OpenLigaDB verisi gösterilirken kaynak atfı görünür olmalıdır. Bzzoiro oran ve handikap kayıtları lisans ayarıyla iç arşive yazılabilir. Bu API’de ham oran alanı yoktur.

## Operasyonlar

`active_postgres_matches` V6 operasyon tablosundaki toplam satır sayısıdır. `pending_final_verifications` kaynaklardan final bildirilmiş ancak iki kaynakla doğrulanmamış satırlar, `quarantined_matches` karantinadaki satırlardır. Bu sayılar kısmen kesişebilir.

`last_collection`, `last_active_ingest`, `last_final_verification` ve `last_archive_run` nesnelerinde `id`, `job`, `status`, `started_at`, `finished_at` ve `report` olur. İlk çalışma öncesinde değer `null`. `last_r2_archive_at` başarılı readback makbuzundaki en son arşiv zamanıdır. `quota` alanında `run_limit`, sağlayıcı bazında `requests`, `bzzoiro_remaining`, `bzzoiro_reset_at` ve `rate_limited[]` bulunur. Kullanılabilir sayaç gözlenene kadar kalan kota `null` olur.

`automation[]` nesneleri `job`, `status`, `started_at`, `finished_at` ve `run_id` içerir. `RUNNING` son kayıtlı başlangıç, `INTERRUPTED` sonraki çalışmada saptanan yarım kalmış işlem, `DEFERRED` kaynak bekleme aralığı, `PARTIAL` kaydedilmiş kısmi sonuç, `FAILED` hata ve `SUCCESS` tamamlanma anlamına gelir. Otomasyon ulaşılamazsa son kaydın zamanını kullanın.

## Tahminler ve performans

`predictions[]` elemanında `match_id`, `model`, `created_at`, `kickoff`, `data_sha256`, `cutoff`, `publishable`, `sufficiency`, `output` ve `evaluated_markets[]` bulunur. Deneysel kayıtta `publishable: false` ve web yanıtında `output: null`. Olasılık vektörü iç tahmin defterinde saklanır. `sufficiency` pazar bazında durum, takım ve lig örneklem sayısı ve kullanılan alt model alanlarını içerir.

`models[]` elemanı `model`, `publishable` ve `markets` içerir. Pazar anahtarları `1X2`, `OVER_2_5`, `BTTS`, `CORNERS_OVER_9.5`, `YELLOW_CARDS_OVER_3.5`, `RED_CARDS_OVER_0.5`. Her pazar için `accuracy`, `brier`, `log_loss` ve `matches` bulunur. Pencere maç başlangıç gününe ve İstanbul takvimine göre hesaplanır. Deneysel performans `publishable: false` ile işaretlenir. Eksik teknik veriye bağlı pazar, örnekleme katılmaz. Geçerli örnek olmadığında `models: []`.

## HTTP hata sözleşmesi

| HTTP | `detail` | Anlam |
| --- | --- | --- |
| 404 | `V6_DAILY_DISABLED` | `V6_DAILY_READ_ENABLED` kapalı |
| 422 | `V6_DAILY_DATE_OUT_OF_RANGE` | Maç aralığı izin verilen takvimin dışında |
| 422 | `V6_DAILY_PERFORMANCE_WINDOW` | Performans gün sayısı 7, 30 veya 90 dışında |
| 422 | FastAPI doğrulama nesneleri | Tarih biçimi veya sayısal parametre aralığı geçersiz |
| 503 | `V6_DAILY_DATABASE_UNAVAILABLE` | PostgreSQL veya V6 şeması erişilemiyor |

Kaynak ve kota arızaları başarılı PostgreSQL okumasında HTTP 200 ile, `coverage` ve `last_collection.report` içinde raporlanır. Doğrulanmamış ve karantinadaki skorlar arayüzde boş gösterilmelidir.

## Mevcut V6 önizleme uyumluluğu

`GET /api/v1/v6-preview` mevcut `summary` ve `fixtures` alanlarıyla bülten döndürür. V6 PostgreSQL okuması açıksa günlük işin uyguladığı paket önceliklidir. İlk bültende arşiv bilgisi henüz yüklenmediyse `summary.status=V6_BULLETIN_READY` ve sıralama boş gelir. Doğrulanmış snapshot hazır olduğunda sonraki istek mevcut arşiv, sıralama ve model raporu alanlarını da döndürür. Bu bilgiler arka planda hazırlanır.

`fixture_id` ile kullanım mevcut analiz JSON biçimini korur. Snapshot hazırlığında `202` ve `V6_VERIFYING_R2`, doğrulanamayan ya da eksik kesimde `503` ve `V6_R2_UNAVAILABLE`, bilinmeyen etkinlikte `404` ve `V6_FIXTURE_UNAVAILABLE` kullanılır. Eski kimlikler, PostgreSQL listesinin dışında kaldığında önceki bülten kaynağıyla çözümlenebilir. [Performans ve aktivasyon](v6-performance-activation.md)
