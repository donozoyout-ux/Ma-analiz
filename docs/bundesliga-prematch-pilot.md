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
- Credential: yayın servisinin geniş R2 anahtarı **kullanılmamalı**. Cloudflare R2 **Temporary Credentials API** (https://developers.cloudflare.com/r2/api/s3/temporary-credentials/) ile kısa ömürlü S3 access/secret/**sessionToken** üretilebilir. İstek `bucket`, `parentAccessKeyId`, `permission: object-read-write`, kısa `ttlSeconds` ve **tam gün prefix** `prematch-evidence/v1/season=2026-2027/league=de.bl1/date=YYYY-MM-DD/` içermelidir. Mümkünse `objects` ile yalnız onaylanan tam anahtarlara sınırla. Cloudflare, path kısıtını desteklediğini belgeliyor; bu hesabın gerçek geçici yetkisi **henüz üretilmedi/doğrulanmadı**. Erişim canlıda doğrulanmadan **NO-GO**.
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


## Cloudflare geçici kimlik bilgisi uygulaması — 5 Aralık 2026

Kaynak: https://developers.cloudflare.com/r2/api/s3/temporary-credentials/ (16 Ekim 2026 güncellemesi) ve https://developers.cloudflare.com/api/resources/r2/subresources/temporary_credentials/methods/create/ . Cloudflare S3 geçici erişimi için **AWS session token** gerekir. Kalıcı genel R2 token'ı aynı amaçla kullanma.

**Kullanıcı/Cloudflare yöneticisinin güvenli işlem adımları** (gerçek pilot için henüz uygulanmadı):

1. Cloudflare panosunda amaçla sınırlı ebeveyn R2 token'ını ilgili bucket düzeyinde hazırla. Token'ı ChatGPT'ye veya PR yorumuna kopyalama.
2. **Maç başlamadan önce** gerçek, zaman damgalı günlük `PLAN_ONLY` raporundaki exact key + SHA-256'ları bağımsız kontrol et. Yeni gün için yeni plan oluştur; 5 Aralık maçının saati geçtiyse geriye dönük kayıt yapma.
3. Cloudflare Temporary Credentials API ile `ttlSeconds` örneğin 900, `permission=object-read-write`, `prefixes` olarak yalnız o günkü `prematch-evidence/v1/season=2026-2027/league=de.bl1/date=.../` ve mümkünse `objects` olarak yalnız izin verilen tam anahtarları belirt. Dönen access/secret/**sessionToken** değerlerini yalnız güvenli yürütme ortamında sakla.
4. `writer_with_temporary_credentials` tam günlük prefix ve `sessionToken` bekler; `apply_exact_plan` yine her key için `exact_object_approval` ister. Bunlar **kod içi sınırlardır, gerçek Cloudflare token kapsamının bağımsız doğrulamasının yerine geçmez.** Yetki/bucket/son kullanma zamanını dış yönetim katmanında ayrıca doğrula.
5. İlk gerçek pilotta **tek maç** seç; onaylanan nesne dışında PUT yapma. Sonra gerçek R2 metadata, SHA-256 geri okuma, `LastModified < kickoff`, aynı anahtarda tekrar idempotency ve sonradan bağımsız FINAL skor mutabakatı için rapor oluştur.

Mevcut kod, token üretme, Cloudflare izin denetimi ve canlı operatör çağrısı içermez. Bunlar yapılıp ayrı onay alınmadan **üretim PUT yoktur**. Testlerde kullanılan `fake-session` sadece in-memory boto3 istemcisinin argümanını kontrol eden test değeridir ve gerçek yetki sayılmaz.
