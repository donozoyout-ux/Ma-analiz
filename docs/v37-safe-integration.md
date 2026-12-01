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
- Günlük tasarımda fikstür alımı ve SQL ingest ayrı sonuçlar verir. Bunların ardından gün sınırı belli `python -m app.jobs.bundesliga_final_reconciliation --day YYYY-MM-DD` dry-run ile aday ve kaynak kanıtı denetlenir. Sonraki yazma işi ancak kapsam, kaynak saklama şartı ve ortam onayı ayrı kaydedilirse düşünülebilir.
- Her iki workflow silme bayrağı false. Saatlik kapalı auto yolu salt okunur lifecycle planı üretir. Plan tamamlanamasa da silme gerçekleşmiş sayılmaz. Scheduler çalıştırma defteri ayrıdır.
- Bu kısıt taslak koddadır. İncelenen `main` revizyonunda saatlik auto için eski repository variable koşulu duruyor. #106'nın varsayılan dal kararı ayrı verilmeli. Bu çalışma GitHub değişkenlerini veya etkin cron tanımını değiştirmedi.
- Birleştirme kararı, release hedefli CI ve inceleme sonrası ayrı verilir. Yayın kararı, Render'ın hedef commit’i, okuma uç noktaları ve kaynak erişimi ayrıca doğrulandığında ayrı verilir. Release push ile koşullu çalışan mevcut upcoming-fixtures işinin koşulları ayrıca kontrol edilmelidir.

## Lig bazında kanıt

Önceki [1–14 Aralık 2026 R2 fikstür denetimi](https://github.com/donozoyout-ux/Ma-analiz/actions/runs/46667835160) ile bu dalın yerel testleri ayrı kanıtlardır. Canlı Render GET denemeleri bu ortamdan HTTP 403 döndürdü. Güncel üretim SQL, bağımsız FINAL ve R2 final kapsamı teyit edilemedi.

| Lig | Önceki fikstür kanıtı | SQL / bağımsız FINAL / R2 final |
| --- | ---: | --- |
| Bundesliga | 18 | İzole zincir geçti, güncel üretim kapsamı bilinmiyor |
| Premier League | 30 | Canlı SQL teyitsiz, bağımsız zincir kurulu değil |
| La Liga | 20 | Canlı SQL teyitsiz, bağımsız zincir kurulu değil |
| Serie A | 20 | Canlı SQL teyitsiz, bağımsız zincir kurulu değil |
| Ligue 1 | 18 | Canlı SQL teyitsiz, bağımsız zincir kurulu değil |
| Belçika Pro League | Veri yok | Canlı SQL teyitsiz, abonelik ve playoff kapsamı gerekli |
| Süper Lig | BLOCKED_SOURCE_LICENSE | 2026–27 lisans engeli korunuyor |

İngiltere, İspanya, İtalya ve Fransa Football-Data.org kapsamında yer alıyor. Bağımsız doğrulama için ayrı birincil kaynak, kesin kickoff, kararlı kimlik eşlemesi ve kullanım koşulu gerekli. Belçika için normal sezon ve playoff erişimleri ayrı doğrulanmalı. [Football-Data kaynak kapsamı](https://www.football-data.org/coverage) · [Kullanım koşulları](https://www.football-data.org/about) · [OpenLigaDB lisansı](https://www.openligadb.de/en/license)
