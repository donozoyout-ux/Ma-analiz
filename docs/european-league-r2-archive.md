# Yeni liglerin R2 arşivi

29 Kasım 2026 tarihli dry-run, sabit OpenFootball revizyonlarındaki fikstürleri ve iki sayısal değeri bulunan maç sonu skorlarını saydı. Skorlar kaynak tarafından bildirildi. Belçika Jupiler Pro League, OpenFootball JSON'da `be.1`, Belçika ülke deposunda `be1.txt` ile gösteriliyor.

| Lig | Sezon | Fikstür | Tarihli | Kaynak skoru | Son kaynak skoru | Kaynak |
| --- | --- | ---: | ---: | ---: | --- | --- |
| Serie A (`it.1`) | 2024–25 | 380 | 380 | 380 | 2025-05-25 | [Italy TXT][it24] |
| Serie A | 2025–26 | 380 | 380 | 380 | 2026-05-24 | [Italy TXT][it25] |
| Serie A | 2026–27 | 380 | 380 | 50 | 2026-09-20 | [JSON][it26] |
| Ligue 1 (`fr.1`) | 2024–25 | 306 | 306 | 306 | 2025-05-17 | [JSON][fr24] |
| Ligue 1 | 2025–26 | 306 | 306 | 306 | 2026-05-17 | [Europe TXT][fr25] |
| Ligue 1 | 2026–27 | 306 | 306 | 45 | 2026-09-20 | [Europe TXT][fr26] |
| Pro League (`be.1`) | 2024–25 | 313 | 313 | 313 | 2025-05-29 | [JSON][be24] |
| Pro League | 2025–26 | 240 | 240 | 121 | 2025-11-28 | [Belgium TXT][be25] |
| Pro League | 2026–27 | 306 | 62 | 1 | 2026-08-07 | [Belgium TXT][be26] |

Belçika 2024–25 dosyası normal sezon ve play-off maçlarını içeriyor. 2025–26 dosyası yalnızca normal sezonu kapsıyor. 2026–27 kaynağındaki 244 tarihsiz fikstür günlük arşiv kapsamı dışında. Sezon dosyalarında gelecekteki tarihli fikstürler de bulunabilir.

JSON'da Serie A 2024–25 ve 2025–26 için sırasıyla 370 ve 344 skor, Ligue 1 2025–26 ve 2026–27 için 282 ve 41 skor, Belçika 2025–26 için 104 skor vardı. Tablodaki sabit ülke dosyaları bu kapsamları genişletiyor. Belçika 2026–27 JSON dosyası bulunamadı. Dört OpenFootball deposunun sabit revizyonlarındaki lisans CC0 1.0. [JSON lisansı][json-license] · [Italy lisansı][it-license] · [Europe lisansı][eu-license] · [Belgium lisansı][be-license]

Football-Data.co.uk alternatif olarak incelendi. Yayımlanmış kullanım koşulları ücretsiz dosyaları kişisel kullanım veya akademik araştırmayla sınırlıyor. Bu dosyalardan veri alınmadı. [Kullanım koşulları][fd-policy]

## Dry-run ve pilot

Komutları `backend` dizininden çalıştır.

```sh
python -m app.jobs.european_league_r2
python -m app.jobs.european_league_r2 --league fr.1 --season 2024-2025 --date 2025-05-17
```

Toplu dry-run 806 tarih bölümünü Parquet'e yazıp bellekte tekrar okur. Pilot adayı 9 maç ve 9 kaynak skoru içeriyor. Pilot dry-run çıktısı kaynak ve Parquet SHA-256 değerlerini, satır sayısını ve tek lig, sezon, tarih ve manifest içeriğine bağlı onay değerini gösterir. Canlı pilot için açık kullanıcı onayı gerekir. Onay alınırsa aynı kapsam komutuna dry-run çıktısındaki değer `--approval` ile verilir.

Pilot mevcut R2 istemcisini ve koşullu nesne oluşturma işlemini kullanır. Günlük Parquet ve manifest kendi SHA-256 değerleriyle adreslenir. Parquet gövdesi ve satır sayısı doğrulandıktan sonra manifest yayımlanır. Yeni gözlem eski dosyaları koruyarak yeni bir sürüm oluşturur. Aynı içeriği yeniden çalıştırmak yayımlanma sırasını değiştirmez.

API her gün için depoda onaylanan en yeni kaynak revizyonunu seçer. Bir maç farklı tarihlerde görünürse en yeni kaynak revizyonundaki kayıt kullanılır. Aynı sabit revizyon tek ham SHA-256 ve her tarih için tek satır kümesiyle temsil edilir. Tarih veya skor sayısı üzerinden eşitlik çözülmez. Maç kimliği bazında farklı skorlar veya daha önce görülen bir skorun kaybolması arşiv okumasını durdurur. Güncelleme için upstream commit soy zinciri, veri ve lisans incelenir, yeni tam commit SHA'sı `SOURCE_REVISIONS` sırasının sonuna eklenir ve kapsam yeniden dry-run'dan geçirilir.

## Dört sezon için toplu plan

`european_archive_batch` yedi ligi 2024–25 ile 2027–28 arasında kapsar. Almanya, İngiltere ve İspanya OpenFootball JSON kullanır. Türkiye için yalnızca önceki onaylı 2024–25 ve 2025–26 sabit dosyaları kullanılır. Türkiye'nin sonraki iki sezonu `BLOCKED_SOURCE_LICENSE`, diğer 2027–28 kapsamları `WAITING_FOR_SOURCE` döner. Tarihsiz fikstürler günlük dosyaya alınmaz. Kaynak skoru, ileri tarihli fikstür ve tarihi geçmiş veya bugün olan skorsuz kayıt ayrı durumlar olarak raporlanır. Skorsuz satırın oynandığı varsayılmaz. Oran alanı `NOT_AVAILABLE` döner.

`backend` dizininde salt okunur denetim ve tam plan:

```sh
python -m app.jobs.european_archive_batch --require-r2 --output archive-report.json
```

Komut mevcut sezon arşivlerini ve günlük manifestleri kendi doğrulayıcılarından okur. Üç pilotu sabit kaynak skorlarıyla karşılaştırır. Birebir eşleşen günler atlanır. Mevcut günle kısmi eşleşme, çelişkili skor veya farklı tarihte görünen aynı maç operatör incelemesi için engellenir. Tur bilgisi olan liglerde aynı takımların farklı bir turdaki karşılaşması ayrı değerlendirilir. R2 erişimi olmadan `--require-r2` kaldırılırsa rapor kaynak kapsamını gösterir ve R2 sayıları bilinmiyor olarak kalır.

İlk onay adayı Ligue 1, 2024–25, 10 Mayıs 2025 ve en fazla 9 maçtır:

```sh
python -m app.jobs.european_archive_batch --require-r2 --league fr.1 --season 2024-2025 --start 2025-05-10 --end 2025-05-10 --max-matches 9
```

Bir parti en fazla 7 tarih, 70 maç, 14 yeni nesne ve 4 MiB içerir. İlk aday için limit 9'dur. Kapsam, kaynak revizyonu, ham SHA-256 ve planlanan satırlar tek onay değerine bağlanır. GitHub Actions canlı işi yalnızca manuel tetikleme ve `european-r2-batch-approval` ortamının zorunlu inceleyici onayıyla çalışır. İş, onaydan sonra yeni bir salt okunur envanterden kapsam değerini hesaplar. Workflow arayüzünde düğme görünmezse kayıtlı workflow, GitHub REST API ile hedef dal belirtilerek tetiklenebilir.

Yazma sırasında Parquet önce koşullu olarak oluşturulur, HEAD/GET ile doğrulanır ve manifest en son yayımlanır. Ardından API'nin arşiv okuyucusu aynı satırları geri okur. Hata sonraki günleri durdurur. Aynı kapsamla yeniden çalıştırmak doğrulanmış günleri atlar ve daha önce doğrulanan dosyaları korur.

## Tam kapsamlı çalıştırma

`european-archive-full-backfill.yml` varsayılan olarak salt okunur plan üretir. Manuel `live` çalıştırmada önce tüm envanter denetlenir ve GitHub run kimliği, Git commit'i, kaynak SHA-256 değerleri ve yazılacak her günlük nesnenin makbuzu tek `approval-manifest.json` dosyasına bağlanır. İş özeti ve plan artifact'i ortam incelemesinden önce erişilebilir. İlk kayıt için yapılan push doğrulaması yalnızca plan işini çalıştırır.

Yazma işi `european-r2-batch-approval` ortamında bekler ve GitHub inceleme geçmişinde yetkili kişinin açık onayını doğrular. Ön kontrol onaylanmış plana yeni gün eklenirse durur. Partiler en fazla yedi ardışık takvim günü, 70 maç ve 4 MiB içerir. Skorlu günler önce işlenir. Aynı güne ait skorlu ve skorsuz satırlar aynı değiştirilemez nesnede kalır. Skorsuz maçlar `FIXTURE_ONLY` olarak saklanır.

Durdurulan çalıştırma sonrasında yeni bir manuel çalıştırma güncel R2'yi baştan okuyup doğrulanmış günleri atlar ve kalan kapsam için yeni onay bekler. Başarısız partide kalan iş durur. Rapor yalnızca API okuyucusundan geri doğrulanan partileri başarılı sayar.

[it24]: https://github.com/openfootball/italy/blob/48954d163c312aa705efacb64f771267031fe6eb/2024-25/1-seriea.txt
[it25]: https://github.com/openfootball/italy/blob/48954d163c312aa705efacb64f771267031fe6eb/2025-26/1-seriea.txt
[it26]: https://github.com/openfootball/football.json/blob/e6744429ee395bc86f247348c6184bb08d4eb361/2026-27/it.1.json
[fr24]: https://github.com/openfootball/football.json/blob/e6744429ee395bc86f247348c6184bb08d4eb361/2024-25/fr.1.json
[fr25]: https://github.com/openfootball/europe/blob/63df627f3c87ce71708f016522ea236cf74332c3/france/2025-26_fr1.txt
[fr26]: https://github.com/openfootball/europe/blob/63df627f3c87ce71708f016522ea236cf74332c3/france/2026-27_fr1.txt
[be24]: https://github.com/openfootball/football.json/blob/e6744429ee395bc86f247348c6184bb08d4eb361/2024-25/be.1.json
[be25]: https://github.com/openfootball/belgium/blob/1166d3c9c5725aec01e1bbeaa20f6467e39ddbb8/2025-26/be1.txt
[be26]: https://github.com/openfootball/belgium/blob/1166d3c9c5725aec01e1bbeaa20f6467e39ddbb8/2026-27/be1.txt
[json-license]: https://github.com/openfootball/football.json/blob/e6744429ee395bc86f247348c6184bb08d4eb361/LICENSE.md
[it-license]: https://github.com/openfootball/italy/blob/48954d163c312aa705efacb64f771267031fe6eb/LICENSE.md
[eu-license]: https://github.com/openfootball/europe/blob/63df627f3c87ce71708f016522ea236cf74332c3/LICENSE.md
[be-license]: https://github.com/openfootball/belgium/blob/1166d3c9c5725aec01e1bbeaa20f6467e39ddbb8/LICENSE.md
[fd-policy]: https://football-data.co.uk/contact.php
