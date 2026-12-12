import { StatusPill } from '@/components/ds/status'
import type { PredictionRecord } from '@/lib/data'

export function RecordStatus({ status }: { status: PredictionRecord['status'] }) {
  if (status === 'eksik') return <StatusPill tone="neutral">Yetersiz veri</StatusPill>
  if (status === 'degerlendirildi') return <StatusPill tone="neutral">Değerlendirildi</StatusPill>
  if (status === 'kazandi') return <StatusPill tone="positive">Doğru</StatusPill>
  if (status === 'kaybetti') return <StatusPill tone="negative">Yanlış</StatusPill>
  return <StatusPill tone="neutral">Bekliyor</StatusPill>
}
