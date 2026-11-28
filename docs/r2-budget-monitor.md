# MA-ANALİZ — R2 ücretsiz katman ve aylık kullanım uyarısı

**Durum:** Hazırlanmış, varsayılan olarak KAPALI. Henüz Cloudflare'a bağlanmadı.
**Güvenlik:** Salt okunur Cloudflare GraphQL Analytics; R2 List/Get/Put/Delete veya
SQL erişimi yok. Üretim Render ayarları değişmez. GitHub Actions her gün çalışır
**yalnızca PR ana dala birleştirilip gerekli sırlar ve etkinleştirme değişkeni
tanımlandıktan sonra**. Draft PR bunu çalıştırmaz.

## Ne ölçülür?

Cloudflare hesabındaki **bütün R2 bucketlarının** toplamı (yalnız MA-ANALİZ
bucketı değil); ücretsiz haklar da hesap düzeyindedir:

| Metrik | Standard ücretsiz hak | 80% uyarı | 95% kritik |
|---|---:|---:|---:|
| Depolama **anlık göstergesi** | 10 GB | 8 GB | 9,5 GB |
| A tipi istekler / takvim ayı (UTC) | 1.000.000 | 800.000 | 950.000 |
| B tipi istekler / takvim ayı (UTC) | 10.000.000 | 8.000.000 | 9.500.000 |

100% eşiğinde EXCEEDED durumunu raporlar. Depolama kotası aslında **GB-ay**
üzerinden faturalandırılır, anlık 10 GB ölçüsü **yalnızca erken uyarı göstergesidir**.
Aylık faturalama döneminin başlangıcı takvim ayından farklı olabilir. Standard
dışı Infrequent Access (ayrı tarifeli), veri çekme maliyetleri, vergiler,
minimum ücretler, Cloudflare'ın geç ölçümleri ve başka ürünler maliyet
hesabına girmez. \`rough_standard_usd_run_rate\` sadece yaklaşık bilgi;
**fatura veya ödeme talimatı değildir**. İade ya da ödeme garantisi oluşturmaz.

Kaynaklar:
- https://developers.cloudflare.com/r2/pricing/
- https://developers.cloudflare.com/r2/platform/metrics-analytics/
- https://developers.cloudflare.com/billing/manage/budget-alerts/

## Aktivasyon — kullanıcı tarafından tamamlanması gereken adımlar

1. Cloudflare > My Profile > API Tokens > Create Custom Token.
   **Account > Account Analytics > Read** yetkisi seç, yalnız ilgili
   Cloudflare hesabını kapsa. **R2 Object Read/Write veya Edit verme.**
2. Cloudflare hesabının Account ID değerini not et. API token'ını
   **sohbete, GitHub koduna veya issue yorumuna yazma**.
3. GitHub repo > Settings > Secrets and variables > Actions > Secrets:
   \`CF_ACCOUNT_ID\` ve \`CF_ANALYTICS_TOKEN\` değerlerini ekle.
4. Aynı yerde **Variables** bölümüne \`R2_BUDGET_MONITOR_ENABLED=true\` ekle.
   Bu değişken yoksa veya \`false\` ise izleme isteği yapılmaz.
5. Draft PR'daki offline testler başarılı olunca PR'ı onaylayarak birleştir.
   **Otomatik merge yapılmaz.** Varsayılan dalda etkinleşince
   \`R2 Free Tier Budget Guard\` workflow'u her gün UTC 07:17'de çalışır.
   İstersen GitHub Actions > R2 Free Tier Budget Guard > Run workflow
   üzerinden manuel çalıştır. Monitor yalnız \`schedule\` ve \`workflow_dispatch\`
   olaylarında çalışır; pull_request üzerinde ağ erişimi yoktur.
6. Eşik aşılırsa ay başına bir \`r2-budget\` etiketli GitHub issue açılır.
   %95/%100 gibi yeni seviyelerde aynı issue güncellenir. GitHub bildirimleri
   hesabının notification tercihlerine bağlıdır; garantili e-posta değildir.
   Ölçüm okunamazsa UNKNOWN uyarısı ve başarısız workflow üretilir.
   GitHub Actions iş özeti ve 14 gün saklanan JSON artifact'i ölçümleri gösterir.

## Cloudflare'ın kendi resmî fatura e-posta uyarısı

Ayrıca Cloudflare dashboard > **Manage Account > Billing > Billable Usage >
Create budget alert** üzerinden örneğin USD 1 sınırı için e-posta uyarısı tanımla.
Bu uyarı **hesap genelindeki ücretli ürünleri** kapsar, R2'ye özel değildir.
Cloudflare'ın resmî sisteminden gelen bütçe uyarısı da harcamayı durdurmaz.
Ödeme/billing denetiminin tek güvenilir kaynağı Cloudflare faturasının kendisidir.

## İzlemenin davranışı

- Bulunmayan, geç gelen, kısmi, beklenmedik GraphQL metriği asla **0** sayılmaz.
- En güncel tarihli bucket örnekleri toplanır; tüm geçmiş anlık görüntüler
  yanlışlıkla GB olarak biriktirilmez.
- Cloudflare'ın tanımadığı yeni işlem türleri varsa REVIEW_UNKNOWN_ACTIONS
  uyarısı oluşur ve yaklaşık ücret değeri verilmez.
- Günlük işte S3/R2 obje API'si, PostgreSQL veya Render kullanılmaz.
- Uyarı sistemi hiçbir şeyi otomatik **silmez veya durdurmaz**.
- Testler tamamen sentetik ve ağsızdır:
  \`cd backend && python -m pytest tests/test_r2_budget_guard.py -q\`

**Not:** R2 kullanım eşiğinde otomatik blokaj yoktur. Fatura riski taşıyan
araçlarda güvenlik için Cloudflare bütçe alarmı ve ayrı hesap uyarıları
birlikte kullanılmalıdır.
