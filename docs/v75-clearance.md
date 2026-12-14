# V7.5 kaynak, sonuç ve kalibrasyon incelemesi

14 Aralık 2026. Kapsam 6.339 Bzzoiro ve 67.240 OpenFootball maçıdır. Yerel denetim için kullanılan ek veri kümeleri toplamı artırmaz.

## Kullanım kararı

| Kaynak | Dahili kullanım | Uygulama ve dağıtım |
| --- | --- | --- |
| [Bzzoiro API lisansı §§2–5](https://sports.bzzoiro.com/docs/api-license/) | Yetkili erişimle toplanan verilerin saklanması, geçmiş analizi, modelleme ve test mümkün. Erişim biterse §5 kapsamı yeniden kontrol edilir. | Kendi uygulamasında gösterim ve ham verinin önemli kısmını yeniden oluşturmaya elvermeyen türetilmiş çıktılar mümkün. Ham sağlayıcı arşivinin bağımsız API, dosya veya veri akışı olarak sunulması yasak. Kapsam dışı ligler kapalı. |
| [OpenFootball JSON](https://github.com/openfootball/football.json), [England](https://github.com/openfootball/england), [Europe](https://github.com/openfootball/europe), [Belgium](https://github.com/openfootball/belgium) | Kamu malı beyanları ve CC0 kapsamında incelendi. Skor dosyaları yerelde yeniden üretilebilir. | Ayrı kaynak kendi şartlarıyla kullanılabilir. Diğer kaynakların hakları bu beyanla genişlemez. Ad, marka ve logo haklarını kapsamaz. |
| [James Curley, engsoccerdata](https://github.com/jalapic/engsoccerdata), [DESCRIPTION](https://raw.githubusercontent.com/jalapic/engsoccerdata/master/DESCRIPTION) | Paket GPL ≥2. Veri kontrolü için kullanıldı. Atıf korunur. | Paketin lisansı tüm üçüncü taraf girdileri için ayrı yeniden dağıtım izni kanıtlamaz. CSV ve eşleştirme kanıtları dahili. Kaynak listesi ortak geçmiş içerebilir. Bu kontrol tek başına bağımsız teyit sayılmaz. |
| [OpenLigaDB](https://www.openligadb.de/lizenz), [API şartları](https://www.openligadb.de/nutzungsbedingungen) | ODbL 1.0. İkinci gözlem olarak okunur. Yerel kontrol kanıtları ayrı tutulur. | Uygulamada üretilmiş eserde görünür atıf gerekir. Veritabanının uyarlanmış sürümü dağıtılırsa ODbL yükümlülükleri değerlendirilir. Toplu yayına dahil edilmez. Kullanıcı girişleri resmî federasyon teyidi sayılmaz. |

**Karar** — Özel depolama ve dahili araştırma uygun. Birleşik ham arşiv için toplu dağıtım izni yok. Bu inceleme sağlayıcıların yayımlanmış şartlarını temel alır. Marka veya bahis ürünü ruhsatı konusunda görüş içermez. V7.4.4 logolarına ilişkin bağımsız görsel haklar bu incelemenin dışındadır.

## Skor kontrolü

OpenLigaDB için 36 geçmiş sezon yanıtı ile 2026/27 Premier League ve Bundesliga dosyaları yerel olarak işlendi.
Lig, sezon, tarih, iç/dış saha, benzersiz takım eşlemesi, en az 10 maçlık takvim kanıtı ve normal süre sonu kontrol edildi.
Doğrudan uyuşan 6.740 ek arşiv ve 773 temel arşiv skoru var. Yedi uyuşmazlıkta [ayrı maç raporları](../backend/app/archive/v75_score_reviews.json) mevcut skorları destekledi. Orijinal 7 uyuşmazlık makbuzda korunur.
Başka bir skor, tarih, taraf veya lig aynı raporla otomatik onaylanamaz. Denetim özeti SHA-256 `0d04032d251f8993756118ebbe3aa0821ce00ac864fa708de84b39ef8862c8e7`.
7.520 ayrı kaynak kontrolü yapıldı. 66.059 satır için bu ilave kanıt mevcut değil. Tümünün farklı ilk kaynaklardan geldiği iddia edilmez. 73.579 satırın tamamı otomatik eğitim için onaylanmadı.

Çevrimiçi kontrol 2026/27 Premier League için yalnızca sağlayıcı sezonu 5996, iki takım kimliği, ad eşlemesi, tam başlangıç saati, tekil kayıt ve 90 dakika bitiş skoru eşleştiğinde kabul edilir. UEFA kapsamına kimlik aktarılmaz. 5 İngiltere ve 3 Almanya kaydı yerel defterde doğrulandı. Ana tahmin başarısına geçmişten yeni kayıt yazılmadı.

## Kalibrasyon

Sabit Elo ve Poisson parametreleri değişmedi. En olası sınıfın doğruluğu için düzenlileştirilmiş lojistik kalibrasyon, her pazar için 3.371 maçtan öğrenildi. Eğitim 1 Şubat 2026 öncesidir. Doğrulama 1 Şubat–5 Ağustos, son kontrol 6 Ağustos ve sonrasıdır. Gün içindeki sonuçlar aynı günün özelliklerine katılmaz. Kontrol sonuçlarının hiçbiri katsayı uyumuna katılmaz. Bu tarih aralığı önceki provalarda da görüldüğünden yeni prospektif deneme gereklidir.

| Pazar | Doğrulama n | Son kontrol n | Brier ham → düzeltilmiş | Log loss ham → düzeltilmiş | Yeni seçim |
| --- | ---: | ---: | --- | --- | --- |
| 1X2 | 991 | 820 | 0,232478 → 0,232354 | 0,656452 → 0,656233 | Yalnızca deneysel |
| 2,5 | 985 | 812 | 0,234721 → 0,236844 | 0,661673 → 0,666371 | Kapalı |
| KG | 993 | 823 | 0,244784 → 0,245176 | 0,682691 → 0,683433 | Kapalı |

Brier değeri iki dönemde de iyileşmeli, log loss kötüleşmemeli. Sınıf başı olasılık diliminde en az 30 örnek aranır. Başarı istatistikleri geçmiş tahminlerden yeniden üretilmez. Eski defteri koruyun. Yeni cal-v2.json yerelde yeniden üretilebilir. Onaylı geçişte worker'ın cal.json dosyası bu sürümü gerektirir. Eski kalibrasyon ile yeni seçim yapılamaz.

## Çevrimdışı denetimi tekrar çalıştırma

Backend dizininde mevcut yerel kanıtlarla çalıştırılır. Ağ bağlantısı ve gizli anahtar gerektirmez.

```python
import os
from pathlib import Path
from app.archive.versioned_archive import Archive
from app.archive.v75_score_audit import audit
from app.analysis.v75 import calibrate
from app.jobs.v6610_daily import clock
root = Path(os.environ["LOCALAPPDATA"]) / "MacAnaliz"
base = Archive(lambda k: (root/"v721-rc"/"isolated"/k).read_bytes(),
               "fa8bed7ce653704d27a7f459d58debf2ccd61042269575ccb58a39ec9acdfe82")
print(audit(root/"v75-history", root/"v75-proof", base))
print(calibrate(base, clock())["scores"])
```

OpenLigaDB kaynak dosyaları, yerel imzalar, bireysel tahminler, günlük dosyalar ve Parquet paketleri GitHub'a aktarılmaz.
