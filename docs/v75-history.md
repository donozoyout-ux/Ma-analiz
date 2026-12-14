# V7.5.3 • İzole skor arşivi

14 Aralık 2026 provası yerelde tamamlandı. Üretim yazımı, Bzzoiro çağrısı ve eğitim yapılmadı.

## Kanıt ve sınırlar

- V5.18 manifesti ve 225 Parquet bölümünün SHA-256, boyut, kapsam ve satır kontrolü geçti. 63.231 adayın bağımsız sonuç ve normal süre doğrulama bayrakları kapalıydı. Doğrudan hiçbiri yükseltilmedi. 6.339 maçlık temel arşivle çakışan tüm lig-sezonlar (5.335 eski aday) dışarıda tutuldu. Eski toplamlar eklenmedi.
- Mevcut 104 OpenFootball JSON ve 135 TXT kaynağı yerel Git blob kimliğinden tekrar okundu. Belçika 2021-22 TXT başlık uyuşmazlığı nedeniyle kullanılmadı. Sadece eksik eski sezonlar için 85 JSON (2010–19 başlangıçlı sezonlar) ve 40 İngiltere TXT (2000–09 başlangıçlı) dosyası alındı. Kamu malı [football.json](https://github.com/openfootball/football.json), [England](https://github.com/openfootball/england) ve [Europe](https://github.com/openfootball/europe) verileri kullanıldı.
- [James Curley, engsoccerdata](https://github.com/jalapic/engsoccerdata) deposundan 12 CSV yerel karşılaştırma için indirildi. Almanya ikinci lig yinelenen dosyası kullanılmadı. Paket GPL ≥2 lisansı bildirir. Ham CSV dağıtılmadı. Kaynaklar yukarı akışta ortak kökenli olabilir. İki dosya ailesindeki uyuşma, bağımsız resmî federasyon teyidi anlamına gelmez. Güncel karar [lisans incelemesinde](v75-clearance.md) yer alır. Birleşik ham dağıtım ve otomatik eğitim kapalıdır.
- Sezon ve lig içinde takımın en az 10 iç/dış saha tarihinin uyuşması, karşılıklı en az %90 takvim kapsamı, tekil eşleşme, normalize adların birbirini içermesi, aynı gün, aynı ev/deplasman ve tam skor eşitliği arandı. Sonuç bilgisi takım eşleştirmede kullanılmadı. Aynı gün ters eşleşmeler de mükerrer sayılır. Ligler arası takım kimliği oluşturulmadı.
- 74.540 karşılaştırma adayından 67.240 skor kaydı (49.657 eski, 17.583 yakın dönem) kabul edildi. 7.300 aday tutuldu. 15 lig, 25 sezon, 177 bölüm. Temel arşivle toplam 73.579 skor. Temel arşivde 5.291 satırda iki takım için korner, ilk yarı korneri, sarı ve kırmızı kart ile hakem mevcut. İlk yarı skoru bu tanıma dahil değildir. Ek pakette teknik veri yoktur. Eksik alanlar sıfır sayılamaz.
- 178 nesne, toplam 1.272.089 bayt. Okuyucunun tamamını tek süreçte sırayla tararken ölçülen Windows tepe çalışma kümesi 66,61 MiB. Bu ölçüm 512 MiB Render üzerinde Next.js ve FastAPI birleşik yük testi değildir. Her okuyucu iki Parquet bölümü tutar.

## Tekrarlama

Backend kökünde mevcut yerel girdi dizinleri ile çalıştırın. Ham kaynak dizininin Git ağaç listeleri ve seçili blob kimlikleri kodda sabitlenmiştir. Gerçek dosyalar Git deposunda yer almaz.

```python
from pathlib import Path
import os
from app.archive.v75_history import build, Reader
home = Path(os.environ['LOCALAPPDATA']) / 'MacAnaliz'
root = home / 'v75-history'
stats, pin, plan = build(Path.home()/'Desktop/Maçanaliz/backend/.local', home/'v721-rc', root)
reader = Reader(lambda key, n: (root/key).read_bytes(), pin)
assert sum(reader.read(*key).num_rows for key in reader.parts) == stats['score_only']
print(stats, pin, plan)
```

Kullanılacak tek liste `plan-7a8a7a646c0aadef48c3ed3437a87e6e556707f564ed474a029033dc604be7dd.json`. Ön çalışma dosyalarını dahil etmemek için klasör taramasıyla yükleme yapılmamalı. Manifest SHA-256 `9f7f460bc447c2eac21dbc5097047e20f6d335a240786296089f9bf960bd14ae`. Aktarım kararı beklemede.
