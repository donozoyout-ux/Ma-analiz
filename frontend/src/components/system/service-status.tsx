import { StatusPill } from '@/components/ds/status'

export type ServiceState = 'bilinmiyor' | 'saglikli' | 'uyari' | 'bakim' | 'hata'

export function ServiceStatus({ status }: { status: ServiceState }) {
  if (status === 'bilinmiyor') return <StatusPill tone="neutral">Bilinmiyor</StatusPill>
  if (status === 'saglikli') return <StatusPill tone="positive">Sağlıklı</StatusPill>
  if (status === 'uyari') return <StatusPill tone="warning">Uyarı</StatusPill>
  if (status === 'bakim') return <StatusPill tone="neutral">Bakımda</StatusPill>
  return <StatusPill tone="negative">Hata</StatusPill>
}

export type JobState = 'bilinmiyor' | 'basarili' | 'kismi' | 'basarisiz'

export function JobStatus({ status }: { status: JobState }) {
  if (status === 'bilinmiyor') return <StatusPill tone="neutral">Bekleniyor</StatusPill>
  if (status === 'basarili') return <StatusPill tone="positive">Başarılı</StatusPill>
  if (status === 'kismi') return <StatusPill tone="warning">Kısmi</StatusPill>
  return <StatusPill tone="negative">Başarısız</StatusPill>
}
