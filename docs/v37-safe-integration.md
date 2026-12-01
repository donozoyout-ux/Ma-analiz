# V3.7 günlük veri zinciri

Yayın tabanı `codex/render-single-service` üzerindeki `42a42ac`. [PR #104](https://github.com/donozoyout-ux/Ma-analiz/pull/104) arayüz ve arşiv okuması, [PR #106](https://github.com/donozoyout-ux/Ma-analiz/pull/106) retention güvenliği, [PR #107](https://github.com/donozoyout-ux/Ma-analiz/pull/107) bağımsız sonuç doğrulaması ve ilk kaynak çağrısı regresyonunu sağladı.

## Aşamalar ve kanıt

| Aşama | Girdi ve güvenlik sınırı | Başarı kanıtı |
| --- | --- | --- |
| Fikstür | OpenLigaDB API veya sabit revizyonlu OpenFootball arşivi | Kapsamı ve lisansı geçen manifest, Parquet SHA-256, satır sayısı ve tekil kimlik |
| SQL ingest | Var olan Bundesliga işi, resmi sağlayıcı kimliği | Tekrar çalıştırmada aynı UUID ve eski durumun FINISHED üzerine yazılmaması. Panel yalnız güncel SQL satır sayısını gösterir. |
| Bağımsız FINAL | OpenLigaDB ve Football-Data.org, UTC gün başına en çok 10 aday | Kesin kickoff, takım ve kaynak kimlikleri, gerçek final skoru, en fazla 15 dakikalık gözlemler ve onaylı kaynak politikası |
| R2 final arşivi | Bağımsız kanıtın defteri ile aynı SQL doğrulama damgası | Değişmez Parquet, SHA-256 ve satır sayısı, SQL alındı kaydı ve history API geri okuması. Yeniden çalıştırma önceki anahtarı doğrular. |

Genel sonuç ingest'i tek kaynaklı OpenLigaDB Bundesliga skoruna bağımsız doğrulama damgası eklemez. Bundesliga günlük işinin fikstür anlık görüntüsünde skorlar null kalır. Kapsamdaki eski SQL damgaları için scheduler arşivi, bağımsız kanıtı doğrulamadıkça sonuç nesnesi yazmaz. Korner, kart ve handikap için doğrulanmış veri bulunmayan alanlar boş kalır.

## Varsayılan dal ve Render

- Schedule dosyalarının etkin tanımı `main` dalındadır. Mevcut `daily-verified-r2-upcoming.yml` veri okuma/yazma kodu için yayın dalını checkout eder. Bu taslak yeni bir schedule veya canlı tetikleme eklemez.
- Günlük salt okunur prova sırası fikstür kapsamı, SQL ingest adayları, bağımsız FINAL ve final arşivi geri okumasıdır. Fikstür ve SQL günü İstanbul saatine göre seçilir. `bundesliga_daily --date YYYY-MM-DD` açık tarihi kullanır. Ayrı `bundesliga_final_reconciliation --day YYYY-MM-DD` aşaması bir UTC günü tarar. Dry-run eşleşmesi `DRY_RUN_READY`, boş tarama `NO_ELIGIBLE_FINALS`, uyuşmazlık `PARTIAL` olarak raporlanır. Arşiv yazımı için kaynak saklama koşulu, kapsam ve ortam onayı ayrı kaydedilmelidir.
- Her iki workflow silme bayrağı false. #106 ile gelen yapılandırılabilir retention süresi korunur ve taslak workflow yayın dalındaki 48 saat değerini taşır. Saatlik kapalı auto yolu salt okunur lifecycle planı üretir. Plan tamamlanamasa da silme gerçekleşmiş sayılmaz. Scheduler çalıştırma defteri ayrıdır.
- Bu kısıt taslak koddadır. İncelenen `main` revizyonunda saatlik auto için eski repository variable koşulu duruyor. #106'nın varsayılan dal kararı ayrı verilmeli. Bu çalışma GitHub değişkenlerini veya etkin cron tanımını değiştirmedi.
- Birleştirme kararı, release hedefli CI ve inceleme sonrası ayrı verilir. Yayın kararı, Render'ın hedef commit’i, okuma uç noktaları ve kaynak erişimi ayrıca doğrulandığında ayrı verilir. Release push ile koşullu çalışan mevcut upcoming-fixtures işinin koşulları ayrıca kontrol edilmelidir.

## Lig bazında kanıt

Önceki [1–14 Aralık 2026 R2 denetimi](https://github.com/donozoyout-ux/Ma-analiz/actions/runs/46667835160) tarihsel bir kayıttır. Aşağıdaki canlı sayılar 1 Aralık 2026 tarihindeki iki yeni, salt okunur Render API isteğinden gelir. Her iki yanıtta da yalnız `FIXTURE_ONLY` satırları vardı ve kaynak hata listesi boştu. OpenLigaDB kaynağı ayrıca 28 Kasım–8 Aralık bülteninde Bundesliga için 9 programlanmış maç ve 8 kaynak beyanı sonucu döndürdü. Bu sonuçlar bağımsız FINAL kanıtı sayılmaz.

| Lig | Önceki R2 denetimi | Canlı R2 fikstürü 1–7 / 8–14 Aralık | Üretim SQL | Bağımsız FINAL | R2 final arşivi |
| --- | ---: | ---: | --- | --- | --- |
| Bundesliga | 18 | 9 / 9 | Teyitsiz | İzole PostgreSQL zinciri geçti | İzole R2 ve history HTTP geçti |
| Premier League | 30 | 20 / 10 | Teyitsiz | Zincir kurulmadı | Teyitsiz |
| La Liga | 20 | 10 / 10 | Teyitsiz | Zincir kurulmadı | Teyitsiz |
| Serie A | 20 | 10 / 10 | Teyitsiz | Zincir kurulmadı | Teyitsiz |
| Ligue 1 | 18 | 9 / 9 | Teyitsiz | Zincir kurulmadı | Teyitsiz |
| Belçika Pro League | Veri yok | Veri yok | Teyitsiz | Normal sezon ve playoff kapsamı gerekli | Teyitsiz |
| Süper Lig | BLOCKED_SOURCE_LICENSE | BLOCKED_SOURCE_LICENSE | Teyitsiz | 2026–27 lisans engeli | Teyitsiz |

Canlı SQL kapsamı, bağımsız FINAL ve final R2 arşivi teyit edilemedi. Kontrol sırasında üretim fixture-status uç noktası HTTP 404, pipeline-status HTTP 503 döndürdü. Fikstür okumaları [1–7 Aralık](https://ma-analiz-2.onrender.com/api/v1/archive/r2/upcoming-fixtures?day=2026-12-01&days=7), [8–14 Aralık](https://ma-analiz-2.onrender.com/api/v1/archive/r2/upcoming-fixtures?day=2026-12-08&days=7) ve [OpenLigaDB bülteni](https://ma-analiz-2.onrender.com/api/v1/source-bulletin) üzerinden yapıldı.

İngiltere, İspanya, İtalya ve Fransa Football-Data.org kapsamında yer alıyor. Bağımsız doğrulama için ayrı birincil kaynak, kesin kickoff, kararlı kimlik eşlemesi ve kullanım koşulu gerekli. Belçika için normal sezon ve playoff erişimleri ayrı doğrulanmalı. [Football-Data kaynak kapsamı](https://www.football-data.org/coverage) · [Kullanım koşulları](https://www.football-data.org/about) · [OpenLigaDB lisansı](https://www.openligadb.de/en/license)
