# V3.6 FINAL doğrulaması ve günlük çalışma tasarımı

[PR #106](https://github.com/donozoyout-ux/Ma-analiz/pull/106) varsayılan dal için silme anahtarını kapatır. [PR #104](https://github.com/donozoyout-ux/Ma-analiz/pull/104) Render yayın dalı için doğrulanmış R2 fikstür kapsamını sunar. Denetim sırasında iki PR da açıktı. V3.6 paneli bu fikstür uç noktasını ve bağımsız FINAL örneklerini sunan ayrı salt okunur uç noktayı kullanır. Bir uç noktaya ulaşılamadığında ilgili aşamanın kanıtı gösterilmez.

## Çalışma sırası

1. Varsayılan daldaki mevcut Bundesliga ingest işi 09.10, 21.10 ve 01.10 TSİ'de çalışır. SQL'deki OpenLigaDB `FINISHED` ve `FINAL` eşleşmeleri, 2026–27 için bir UTC gününde en çok on sonuçla taranır. Maç haftası SQL'de kayıtlı resmi `Spieltag` alanından okunur. Belirsiz hafta veya kapsam aşımı işi durdurur.
2. Tasarlanan saat 02.45 TSİ'dir. Bu saatte güncel UTC tarihi İstanbul tarihinden bir gün geridedir. Otomasyon bu UTC tarihini ve geciken sonuçlar için önceki UTC tarihini ayrı komutlarla denetler. `python -m app.jobs.bundesliga_final_reconciliation --day YYYY-MM-DD` PostgreSQL işlemini salt okunur açar. Taslakta yeni cron veya üretim workflow tetiklemesi yoktur.
3. İki API'nin aynı maç kimliğine bağlanan takım, kickoff ve gerçek tam zamanlı skoru karşılaştırılır. Gözlem kickoff sonrasında ve en fazla 15 dakika eskidir. Kaynak politikası eksikse veya kaynaklar ayrışırsa maç bekletilir. Kanıt doğrulanmadan sonuç arşivi oluşmaz.
4. İleride yazma aşaması ayrı GitHub ortam korumasına bağlanabilir. Ortam, hedef gün, maç sınırı ve koşul onayını almalı. Football-Data hesabı, alan adı ve kalıcı kanıtın saklama koşulları önceden doğrulanmalı. Temiz dry-run yazma yetkisi vermez. Önce doğrulama kanıtı R2 Parquet olarak yazılıp okunur, sonra SQL doğrulama damgası kaydedilir. Fikstür ve sonuç parçaları ancak kanıt, SHA-256, satır sayısı ve geçmiş API dönüşü sağlamsa arşivlenmiş sayılır. Aynı anahtarlar tekrar okunur. Kanıt nesnesi yazılıp SQL commit kesilirse nesne yetim kalabilir. Sonraki çalıştırma SQL defterine bağlı kanıtı kullanır. Yetim nesne otomatik silinmez.
5. Saatlik retention `auto` kontrolü `AUTO_RETENTION_DELETE_ENABLED=false` ile salt okunur lifecycle planını çalıştırır. Mevcut scheduler defteri, çalıştırma sonucunu kaydeder. Render süreci ayrı yayın dalından yalnız okuma uç noktalarını sunar. Render başlangıcı veya arayüz bir doğrulama işi tetiklemez. #104 ve V3.6 okuma değişiklikleri yayın dalına uyarlanmadan canlı panel kapsamı doğrulanmış sayılmaz.

## Lig kapsamı ve kaynak koşulları

Fikstür sütunu 1–14 Aralık 2026 için [önceki salt okunur arşiv kanıtını](https://github.com/donozoyout-ux/Ma-analiz/actions/runs/46667835160) gösterir.

| Lig | Önceki R2 fikstür kapsamı | Bağımsız FINAL ve sonraki adım |
| --- | --- | --- |
| Bundesliga | 18 | Yerel SQL → resmi kaynak biçimleri → Parquet → history API ve tekrar çalıştırma testi. OpenLigaDB ODbL 1.0 ve Football-Data API. Canlı sözleşme ve hesap koşulları doğrulanmadı. |
| Premier League | 30 | Football-Data ücretsiz kapsamda. Bağımsız bir birincil final kaynağı ve güvenilir takım/maç kimliği eşlemesi gerekli. |
| La Liga | 20 | Football-Data ücretsiz kapsamda. Bağımsız kaynak, lisans ve kesin kickoff eşlemesi gerekli. |
| Serie A | 20 | Football-Data ücretsiz kapsamda. Bağımsız kaynak, lisans ve kesin kickoff eşlemesi gerekli. |
| Ligue 1 | 18 | Football-Data ücretsiz kapsamda. Bağımsız kaynak, lisans ve kesin kickoff eşlemesi gerekli. |
| Belçika Pro League | Veri yok | Jupiler Pro League ve playoff listeleniyor. Abonelik erişimi, playoff kapsamı ve ikinci kaynak kimliği doğrulanmalı. |
| Süper Lig | 2026–27 engelli | `BLOCKED_SOURCE_LICENSE` korunur. |

OpenFootball arşivindeki tarih tek başına kesin kickoff veya bağımsız FINAL kanıtı sağlamaz. Football-Data şartları görünür atıf ister ve abonelik iptali sonrasında alınan veriye sitede atıf yapılmasını sınırlar. OpenLigaDB açık veri lisansı ve API kullanım şartları ayrı değerlendirilir. [Football-Data kapsamı](https://www.football-data.org/coverage) · [Football-Data şartları](https://www.football-data.org/about#terms) · [OpenLigaDB lisansı](https://www.openligadb.de/en/license) · [OpenFootball kaynak açıklaması](https://github.com/openfootball/football.json)
