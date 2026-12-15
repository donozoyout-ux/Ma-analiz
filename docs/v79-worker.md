# V7.9 · Günlük kayıt

Web servisi yalnızca imzalı yayımları okur. Worker ve yayıncı için web başlatma kancası yoktur.
Web üzerinde özel anahtar, yazma yetkisi veya yerel worker yolu tanımlamayın.

## Ayrı worker

Backend dizininde tek örnek olarak `python -m app.jobs.v79_outbox` çalıştırılır.
Bu komut ücretli servis veya zamanlayıcı oluşturmaz. Aynı sağlayıcı hesabında ikinci bir
worker başlatmadan önce mevcut üreticiyi durdurup durumunu ve ortak kotasını devredin.
Dosya kilidi yalnız aynı kalıcı dosya sisteminde geçerlidir.

* MA_ANALIZ_STORAGE_MODE=r2_only, MA_ANALIZ_V6610=1, MA_ANALIZ_R2_READ_ONLY=1.
* Mevcut doğrulanmış R2 okuma profili, manifest pinleri, MA_ANALIZ_INDEX_PUBLIC_KEY,
  sağlayıcı anahtarı ve hesap bütçesi gerekir. Yerel izole çalışmada güvenilir
  MA_ANALIZ_ENV_ROOT seçilir. Mükerrer bucket varsa pilotta v79_pilot.configure
  ile yalnız hedef profili seçin.
* WORKER_VOLUME altında kalıcı durum, UTC kota günlüğü, kilit, analiz ve outbox saklanır.
  WORKER_SIGNING_FILE yalnız worker hesabına okunabilen ham Ed25519 anahtar dosyasıdır.
  Windows DPAPI dosyasını doğrudan kullanmayın. Yetkilendirme olmadan anahtar taşımayın.
* Beş dakikalık kontrol, İstanbul 00.05 / 08.00 / maç öncesi / sonuçlar için 15 dakika
  / 23.55 raporu. Gecikmeler yedi güne kadar tekrar kontrol edilir. 429 sonrası UTC
  günü bitene kadar yeni istek gönderilmez. Son kontrol kalıcı durumdan devam eder.
* OpenLigaDB doğrulaması Bundesliga ve 2026/27 Premier League içindir. Takım kimliği,
  tarih, lig, normal süre ve skor uyuşmalıdır. Teknik sonuçlar ikinci kanıt olmadan
  geçicidir. Tek kaynaklı isabetler bekleyenlerin alt kümesidir.
* Son 92 gün için imzalı indeks önerisi hazırlanır. Önceki nesneler silinmez.
  Teklif dizini ve yerel kanıtlar Git dışında tutulur. Yeni nesneler için
  v671/daily/, v79/daily/ ve son olarak v68/releases/ kullanılır.
  Her sürümde izinleri ve mevcut en son indeksi kontrol edin. Çakışmada durun.
  Ayrı yetkili yayıncı, yalnız incelenmiş planın kanonik SHA-256 onayıyla
  transfer işlemini çağırabilir. Worker kendi kendine yayın yapmaz.
  Yarım kalan aktarımda aynı plan ve dosyaları kullanın.
* İmzalı indeks saati yüklemenin tamamlandığı saat değildir. Kota anlık görüntüsü
  hesap genelindeki tüketimi göstermez. Uzak işlem durumu telemetri yoksa bilinmez.
  Geri dönüş için saklanan önceki doğrulanmış günlük pinler kullanılabilir.
  Otomatik model eğitimi ve veri silme kapalıdır.
