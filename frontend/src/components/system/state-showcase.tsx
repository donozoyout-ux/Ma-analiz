'use client'

import { useState } from 'react'
import { Panel, PanelHeader } from '@/components/ds/panel'
import { Segmented } from '@/components/ds/segmented'
import { EmptyState, ErrorState, LoadingPanel } from '@/components/ds/states'

type State = 'yukleniyor' | 'bos' | 'hata'

export function StateShowcase() {
  const [state, setState] = useState<State>('yukleniyor')
  return (
    <Panel aria-labelledby="states-title">
      <PanelHeader
        id="states-title"
        title="Arayüz durumları"
        description="Tüm sekmelerde kullanılan ortak yükleme, boş ve hata ekranları"
        action={
          <Segmented
            label="Durum seç"
            size="sm"
            value={state}
            onChange={setState}
            options={[
              { value: 'yukleniyor', label: 'Yükleniyor' },
              { value: 'bos', label: 'Boş' },
              { value: 'hata', label: 'Hata' },
            ]}
          />
        }
      />
      {state === 'yukleniyor' && <LoadingPanel />}
      {state === 'bos' && (
        <EmptyState title="Bugün için yayınlanmış maç yok" description="Fikstür kaynakları güncellendiğinde bülten otomatik olarak hazırlanır." />
      )}
      {state === 'hata' && (
        <ErrorState
          title="Veri kaynağına ulaşılamadı"
          description="Bzzoiro istatistik servisi yanıt vermedi. Son doğrulanmış veriler gösterilmeye devam ediyor."
          onRetry={() => setState('yukleniyor')}
        />
      )}
    </Panel>
  )
}
