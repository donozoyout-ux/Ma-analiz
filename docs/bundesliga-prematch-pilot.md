# Bundesliga maç önü R2 kayıt pilotu — ayrı onay kapısı

## Hedef ve gerçek durum

Mevcut PR #131, 5 Aralık 2026 için 25 gerçek fikstürden **6 doğrulanmış başlama saatli Bundesliga maçı** buldu ve **6 bellekte doğrulanan snapshot** üretti. Bunlar **kalıcı olarak R2'ye yüklenmiş değil**. Kalibre edilmiş gerçek tahmin **0**. Bu çalışma, mevcut kanıt kodunu kullanarak **tek bir İstanbul günü / Bundesliga / en fazla 3 maç** için append-only pilot mekanizmasını hazırlar.

**Durum:** KOD / İZOLE TEST; ÜRETİM R2 PUT **NOT_RUN**. API, cron, Render veya varsayılan worker üzerinden etkinleştirilmez. Bu dal release'e merge edilmeden önce #131 ile beraber test edilir.

## İki aşama

1. `plan(day, read_store, max_matches=1..3)`: üretim R2 kaynağını *salt okunur* kullanabilir; dışarıya her kayıt için `key`, `sha256`, `exact_object_approval`, match ID ve doğrulanmış kickoff döndürür. Üretim yazımı **sıfır**; hazırlanan JSON nesneleri `InMemoryObjectStore` içindedir. Plan verisi incelenir ve kaynak lisansı/atıf, maçın henüz başlamaması ve nesne kimlikleri kontrol edilir.
2. `apply_exact_plan(..., approvals=..., scoped_credentials_verified=True)`: **sadece operatörün ayrı açacağı minimum yetkili R2 yazıcısı** ve insan tarafından bağımsız kontrol edilmiş nesne başına onay haritası varsa çağrılabilir. Başta bütün nesneler ve yetkiler doğrulanır; koşullu PUT `IfNoneMatch=*`, metadata SHA-256 ve gerçek R2 geri okuması kullanılır. Mevcut nesnede aynı içerik idempotent yeniden kullanılır; farklı içerik reddedilir. Başlama anına ulaşıldığında kayıt reddedilir.

**Bu fonksiyon hiçbir API endpoint'ine, GitHub workflow'unun otomatik tetiklenmesine veya Render servis başlangıcına bağlanmamıştır.** Bu PR gerçek R2 yazıcısının bağlı olduğunu veya dar yetkili credential bulunduğunu iddia etmez.

## Operasyonel kontrol listesi

- Kaynak: yalnız `de.bl1`; OpenLigaDB'nin onaylı Bundesliga kaynağı ve ODbL atıf/yeniden kullanım koşulları. `tr.1` veya Belçika'ya yazım yok.
- Tarih: yerel İstanbul günü, **yalnız o gün ve maç başlamadan önce**. 5 Aralık maçları için kickoff geçtiyse yeni gün seçilir, geçmişe dönük snapshot yapılmaz.
- Nicelik: ilk gerçek deneme **1 maç**, en fazla 3; 300 R2 okuma bütçesi; **0 Groq çağrısı**; SQL yazımı 0.
- Credential: yayın servisinin geniş R2 anahtarı **kullanılmamalı**. R2 üzerinde yalnız `prematch-evidence/v1/season=2026-2027/league=de.bl1/date=YYYY-MM-DD/` prefix'ine gerekli minimum nesne yazma ve geri okuma izni verildiği bağımsız olarak doğrulanmalı. Sağlayıcının böyle dar yetkiyi destekleyip desteklemediği ayrıca test edilmeli; destek yoksa **NO-GO**.
- Onay: tam key + SHA-256'ları içeren plan kullanıcı tarafından görülüp ayrı ayrı açıkça kabul edilmeli. Plan digest'i anahtar yerine geçmez; `scoped_credentials_verified=True` bayrağı yalnız tamamlanmış dış yetki kontrolünün beyanıdır.
- Readback: geri okunan SHA-256 ve kaynak gözlem zamanı; gerçek R2 `LastModified` değeri kickoff'tan önce; aynı key'de çelişki varsa dur.
- Kısmi hata: önceki append-only nesneler **silinmez**. Hata raporlanır ve sadece doğrulanmış nesneler korunur.
- Sonraki gün: bağımsız FINAL skor doğrulaması, R2 sonuç kanıtı ve settlement; ancak bundan sonra tarihsel holdout veri setine eklenebilir. Eski skorların bugün bulunması geçmişe dönük maç önü kanıtı değildir.

## Değişmeyen güvenlik sınırları

`AUTO_RETENTION_DELETE_ENABLED=false` ve `OPERATIONAL_DELETE_ENABLED=false`.

Otomatik cron yok. Tahmin yayın ledger'ına yazma yok. PostgreSQL INSERT/UPDATE/DELETE yok. Migration yok. Oran veya model olasılığı uydurma yok. Eşikleri düşürme yok. Eklenecek gerçek pilot veri de tek başına 80 holdout / sonuç sınıfı 12 kalibrasyon şartını geçirmez.

## Çalıştırma

Bu PR yalnız Python modülü ve **yalıtılmış pytest sözleşmesi** sağlar. Varsayılan `daily_prediction_worker --dry-run --prematch` çalıştırması yine yalnız InMemory hedefle devam eder. Üretim credential'ı veya gerçek PUT bağlantısı içeren GitHub workflow hazırlanmadı; kullanıcı tarafından plan+kimlik+dar yetki onayı tamamlanmadan yeni otomatik yol açılmamalı.

Test:
`cd backend && python -m pytest -q tests/test_bundesliga_prematch_pilot.py tests/test_prematch_evidence.py`

**Yayın:** Üretim R2 nesnesi 0. Pilot kodu ve testleri GO olması, gerçek R2 yazımı için otomatik GO anlamına gelmez.
