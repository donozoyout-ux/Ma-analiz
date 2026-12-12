# V6 performans ve kısmi aktivasyon

## Önceki okuyucunun fonksiyon profili

12 Aralık 2026 tarihinde Linux’ta tek CPU ve salt okunur üretim R2 girdisiyle ölçüldü. Arşiv 60.293 satır içerdi. `profile_v6_archive.py` çağrı sayısı, geçen zaman ve iş parçacığı CPU zamanını raporlar. İç içe çağrılar ve paralel R2 indirmeleri nedeniyle sütunlar toplanmaz.

| Aşama veya fonksiyon | Çağrı | Geçen saniye | CPU saniyesi |
| --- | ---: | ---: | ---: |
| `load_archive` tüm aşama | 1 | 48,057 | 4,411 ana iş parçacığı |
| R2 nesne indirme ve gövde okuma | 2.048 | 185,592 kümülatif | 7,741 |
| R2 LIST / HEAD | 30 / 2 | 3,770 / 0,157 | 0,341 / 0,016 |
| Parquet `read_table` | 898 | 4,385 kümülatif | 1,375 |
| Arşiv satırı projeksiyonu | 66.810 | 1,257 | 1,104 |
| Mükerrerlik ve skor uyuşmazlığı | 1 | 0,947 | 0,923 |
| Yerel Elo `Replay.apply_day` | 3.486 | 1,982 | 1,976 |
| Avrupa Elo | 1 | 1,398 | 1,397 |
| Poisson dağılımı | 139.745 | 2,432 | 2,424 |
| Dixon–Coles dağılımı | 23.839 | 0,390 | 0,392 |
| Model turnuvası | 1 | 14,418 | 14,411 |

Turnuva zamanına Poisson ve Dixon–Coles çağrıları dahil. `HybridState` 2,905 s ve Avrupa holdout skoru 0,033 s sürdü. [Profil komutu](../backend/scripts/profile_v6_archive.py)

## İstek ve işlemci yolları

- `/api/v1/v6-preview` PostgreSQL’deki güncel, uygulanmış V6 fikstür paketini önce okur. Fikstür ve SQL kapsamı arşiv yüklemesi, skor doğrulaması veya model turnuvası beklemez. Hazır PostgreSQL verisi yoksa önceki sağlayıcı bülteni ayrı ve sınırlı bir iş kuyruğunda çalışır. Hazırlanırken mevcut `202/V6_VERIFYING_R2` yeniden deneme sözleşmesi kullanılır.
- `fixture_id` çağrısı mevcut analiz JSON biçimini ve yayın eşiğini korur. İki takım için ilgili lig dilimleri istek anında okunur. Avrupa kupasında doğrulanmış kimliklerden gelen gerekli yerel lig dilimleri seçilir. Maç profilleri, Elo, model geçmişi ve katsayı girdileri önceden hazırlanır. Türkçe yorum mevcut yorumlayıcıdan gelir. Eksik ya da bozuk snapshot halinde analiz mevcut `503/V6_R2_UNAVAILABLE` hatasına döner, bülten çalışmaya devam eder.
- Web süreci arşiv satırı, Elo eğitimi veya model turnuvası yüklemez. Bellekte doğrulanmış tek manifest, altı lig paketi ve sınırlı küçük yanıt önbelleği tutulur. Isınmış analiz tekrar R2 çağrısı yapmaz. İşlemci arşivi bir kez okur. Birleşim, gereksiz tam arşiv kopyasını veya ikinci dizini oluşturmaz.
- `python -m app.jobs.v6_model_snapshot --output <izole-dizin>` ayrı işlemcide çalışır. Dört İstanbul kesimi üretir ve o güne ait maçları eğitimden çıkarır. Ölçülen çalışmada arşiv okuma 34,15 s, dört kesimi hazırlama 113,76 s. 249 nesnenin toplamı 5.328.062 bayt. Manifest 166.185 bayt ve en büyük lig paketi 72.019 bayt.
- SHA-256 manifesti ve her gzip lig nesnesini doğrular. Boyut, sürüm, arşiv pini, kesim tarihi ve lig kapsamı sınırları uygulanır. Sabit `V6_ANALYSIS_SNAPSHOT_SHA256` veya salt okunur R2 kanal referansı `V6_ANALYSIS_SNAPSHOT_CHANNEL` kullanılır. İkisi tanımlıysa sabit pin öncelikli. `V6_ANALYSIS_SNAPSHOT_DIR` izole yerel okuma seçeneğidir. Maç öncesi ayrı işlemci, pin veya kanal varsa aynı kesimin model girdileriyle yalnız fikstür çiftini değerlendirir.
- Üretim snapshot yayını gelecekte onaya tabidir. Onaylı yetkide hash adlı lig nesneleri ve manifest önce koşullu yazılıp geri okunur. Küçük kanal referansı son olarak güncellenir. Web rolü salt okunur kalır. Bu çalışmada yalnız yerel dosya çıktısı ve izole S3 uyumlu bütünlük testi kullanıldı.

## Kısmi üretim aktivasyonu planı

1. PostgreSQL hedefi ve dar kapsamlı rolleri önceden doğrulayın. [Ayrı onaylı kurulum ve geri dönüş](v6-daily-finalization.md#postgresql-migration-ve-geri-dönüş) ile yalnız V6 tablolarını hazırlayın. Silme kapıları kapalı kalır.
2. Yalnız `fixtures`, `fixture-recheck` ve `active-matches` işlerine yetki verin. Fikstür fonksiyonları model veya R2 yazma kimlik bilgisi gerektirmez. Onaylı ilk kaynak paketini kaydedin, uygulayın ve tekrar uygulamada 0 paket, çift kaynak çakışması ile 7 günlük kapsama sayılarını kontrol edin. Yedi ligdeki bağımsız final eksikliği bu aşamayı bloke etmez.
3. Web rolü V6 tablolarını SELECT ile okur. Ayrı onayla `V6_DAILY_READ_ENABLED=1` bültenin PostgreSQL ayağını açar. Final yayın kapısı ve R2 yazma kapısı kapalı kalır. Ölçümler 2 s eşiği içinde kaldığında fikstür hattı ilerleyebilir. Geri dönüşte web okuma kapısını kapatın ve fikstür tetiklerini durdurun. Mevcut veriler ve paket makbuzları korunur.
4. GitHub, `schedule` tanımını default branch’ten çalıştırır. Bu repo için `main` üzerinde yalnız etkinleştirme amacıyla onaylı küçük bir zamanlayıcı dosyası gerekir. İş kodunu `main`’den almayın. [Kapalı şablon](v6-daily-worker.yml.example), onaylı `codex/render-single-service` commit SHA’sını `V6_DAILY_PRODUCTION_SHA` ile checkout eder. Bu aşamada yalnız fikstür ve aktif kayıt kapısı açılır. Sonuç, arşiv ve analiz işlerinin kapıları ayrı onaylanır. [GitHub schedule kuralları](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#schedule)

## Linux yeniden ölçüm

Bu bölümde web imajı altında Next.js ve FastAPI aynı 512 MiB cgroup’u paylaşır. Fikstürler canlı kaynaklardan izole PostgreSQL’e yüklendi. Lig paketleri üretim arşivinden salt okunur hazırlandı. Son ölçümde aynı üretim R2 okuma kodu, paketleri izole HTTPS nesne sunucusundan GET ile aldı. Bu ölçümler Cloudflare’a giden internet gecikmesini içermez. İzole HTTP S3 testi hash, bozuk nesne reddi ve kanal referansını ayrıca doğrular. Ölçüm, liveness yanıtından sonra gerçek fikstür listesini ve seçilen Premier League maçının yanıtını kullanır.

| Ölçüm | 0,10 CPU / 512 MiB | 0,15 CPU / 512 MiB |
| --- | ---: | ---: |
| Süreç başlangıcından liveness | 51,592 s | 22,697 s |
| Liveness sonrası 38 fikstürlük ilk bülten | 1,603 s | 1,193 s |
| İlk analiz isteğinden doğrulanmış analize | 11,297 s | 5,700 s |
| Liveness sonrası doğrulanmış analiz | 12,900 s | 6,893 s |
| Süreç başlangıcından doğrulanmış analiz | 64,492 s | 29,590 s |
| On sıcak analiz isteği, medyan / en yüksek | 194 / 297 ms | 103 / 198 ms |
| Tepe RAM, Next.js ve FastAPI birlikte | 179,1 MiB | 182,2 MiB |
| Süreç toplam CPU zamanı, başlangıç farkı | 6,71 CPU-s | 4,68 CPU-s |

Her ölçümde soğuk aşamada iki nesne GET’i yapıldı. Biri manifest, diğeri seçilen maçın lig paketi. On sıcak analiz sırasında ek nesne çağrısı yoktu. Sürüm öncesi 0,10 CPU ölçümünde arşiv 460 saniye sonunda hazır değildi. Bu çalışmanın erken HTTPS denemesinde ilk bülten 5,101 s sürdü. Snapshot özeti bülten yanıtından sonraya alındı ve HTTPS bağlantısı yeniden kullanıldıktan sonra yukarıdaki değerler ölçüldü. Süreç başlangıcını da kapsayan 60 s hedefi 0,10 CPU’da 4,492 s aşıldı. [Linux ölçüm komutu](../backend/scripts/benchmark_v6_reader.py)

Karar, izole bülten ve analiz performansı için **GO**. Üretimde ilk aşama yalnız fikstür toplama ve aktif kayıt olabilir. Snapshot kullanımı için ayrı yayın onayı ve gerçek Render/R2 gözlemi gerekir.
