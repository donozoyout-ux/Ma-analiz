'use client'
import { useEffect, useState, use } from 'react'
import { useRouter } from 'next/navigation'
import { AnalysisProgress } from '@/components/analysis-progress'
import { Segmented } from '@/components/ds/segmented'
import { ANALYSIS_MARKETS, useFeed, reportFor, withReport, type Report } from '@/lib/data'
import { Panel, PanelHeader } from '@/components/ds/panel'
import { FormStrip, Meter, ProbabilityBar, TeamBadge } from '@/components/ds/football'
import { StatusPill, Tag, type Tone } from '@/components/ds/status'

import { EligibilityPill, MatchStatusLabel } from '@/components/match/match-parts'
import { ArchiveMarkets } from '@/components/analyst/archive-markets'
import { ArchiveLab, useArchiveModel } from '@/components/analyst/archive-lab'
import { MatchPicker } from '@/components/analyst/match-picker'
import { MatchH2HAnalysis } from '@/components/match-h2h-analysis'
import { buildInsights } from '@/lib/statistical-insights'
import { ChartNoAxesCombined, Info } from 'lucide-react'

export default function AnalystPage({
  searchParams,
}: {
  searchParams: Promise<{ mac?: string; archive?: string; week?: string }>
}) {
  const params = use(searchParams)
  const router = useRouter()
  const selected = params.mac ?? params.archive
  const { publications, matches, loaded, failed, archive } = useFeed(true, params.week === '1')
  const fixture = selected ? matches.find((m) => m.id === selected) : matches[0]
  const [result, setResult] = useState<Report>()
  const [error, setError] = useState('')
  const [attempt, retry] = useState(0)
  const [size, changeSize] = useState('10')
  const [venue, changeVenue] = useState('all')
  useEffect(() => {
    if (!fixture) return
    let active = true
    setError('')
    reportFor(fixture)
      .then((r) => {
        if (active) setResult(r)
      })
      .catch(() => {
        if (active) setError('Takım geçmişi doğrulanamadı.')
      })
    return () => {
      active = false
    }
  }, [fixture?.id, attempt])
  const data = fixture && result?.id === fixture.id ? result : undefined
  const activeFixture = fixture && data && fixture.status !== 'ertelendi' ? fixture : undefined
  const archiveModel = useArchiveModel(activeFixture,size,venue)
  // The initial calendar profile predates the selected game's technical enrichment.
  const technical = archiveModel.d?.technical
  const [refreshError, setRefreshError] = useState(false)
  useEffect(() => {
    setRefreshError(false)
    if (archiveModel.cached || !activeFixture?.calendarFixture || !['IDLE', 'PAUSED'].includes(technical ?? '')) return
    let active = true
    reportFor(activeFixture, true)
      .then(profile => { if (active) setResult(profile) })
      .catch(() => { if (active) setRefreshError(true) })
    return () => { active = false }
  }, [activeFixture?.id, activeFixture?.iso, activeFixture?.calendarFixture, technical, size, venue, archiveModel.scope, archiveModel.cached])
  const missing = failed ? 'Bağlantı hatası' : loaded && archive ? 'Maç bulunamadı' : 'Veri bekleniyor'
  const placeholder = {name:'—', short:'—', form:[]}
  const match = fixture ? (data ? withReport(fixture, data) : fixture) : {
    eligibility:null, id:'', home:placeholder,away:placeholder, date:'—', league:'—', note:missing, score:null,
    model:'—',probs:null,markets:{} as Record<string,number|null>
  }
  const { home, away } = match

  // Adapt V0 Match (from useFeed/adapt) to the MatchH2HAnalysis expected shape:
  // home_team/away_team strings, league_id key, start_time ISO string.
  const m = match as { kickoff?: number; status?: string; home?: { name: string }; away?: { name: string }; league?: string };
  const h2hMatch = fixture ? {
    id: match.id,
    start_time: m.kickoff ? new Date(m.kickoff).toISOString() : '',
    league_name: m.league ?? null,
    home_team: m.home?.name ?? '',
    away_team: m.away?.name ?? '',
    status: m.status ?? '',
    league_id: fixture.leagueKey,
  } : null;
  const insights = data ? buildInsights(data, technical === 'LOADING' && !archiveModel.failed) : []
  const samples = data?.teams.map((t) => t.samples[venue + '-' + size])
  const comparison = ['Atılan gol', 'Korner', 'Tüm kartlar', 'Galibiyet'].map((key, index) => {
    function value(side: number) {
      const sample = samples?.[side]
      if (!sample || sample.form.matches < 5) return null
      return index === 3 ? (sample.form.wins ?? null) : (sample.metrics[key]?.average ?? null)
    }
    return {
      label: ['Gol ortalaması', 'Korner ortalaması', 'Kart ortalaması', 'Galibiyet (son ' + size + ')'][index],
      h: value(0),
      a: value(1),
      fmt: (v: number | null) => (v === null ? '—' : index === 3 ? String(v) : v.toFixed(1)),
    }
  })

  return (
    <AnalysisProgress
      pending={!!selected && (!!fixture || !loaded) && !data && !error && !failed}
      complete={!!data}
      error={selected ? error : undefined}
      onCancel={() => router.push('/mac-merkezi')}
      onRetry={() => {
        setError('')
        retry((n) => n + 1)
      }}
    >
      <div className="flex flex-col gap-5">
        <header className="pitch-lines overflow-hidden rounded-2xl border bg-surface">
          <div className="flex flex-col gap-3 border-b px-5 py-3 sm:flex-row sm:items-center sm:justify-between md:px-6">
            <p className="text-[11px] font-medium uppercase tracking-[0.14em] text-primary">Maç Analisti</p>
            <MatchPicker matches={matches} value={match.id} />
          </div>
          <div className="grid items-center gap-5 p-5 md:grid-cols-[minmax(0,1fr)_auto_minmax(0,1fr)] md:p-6">
            <div className="flex items-center gap-3 md:justify-end">
              <div className="flex min-w-0 flex-col gap-1.5 md:items-end">
                <h1 className="truncate text-lg font-semibold md:text-xl">{home.name}</h1>
                <FormStrip form={home.form} label={home.name} />
              </div>
              <span className="shrink-0 md:order-last">
                <TeamBadge name={home.name} short={home.short} size="xl" logoUrl={data?.teams[0]?.logo_url} />
              </span>
            </div>

            <div className="flex flex-col items-center gap-2 border-y py-3 md:border-0 md:px-6 md:py-0">
              {match.score ? (
                <span className="tabular font-mono text-3xl font-semibold">
                  {match.score[0]} – {match.score[1]}
                </span>
              ) : (
                <span className="tabular font-mono text-3xl font-semibold text-muted-foreground">vs</span>
              )}
              <div className="flex items-center gap-2 text-xs text-muted-foreground">
                {fixture ? <MatchStatusLabel match={fixture} /> : '—'}
                <span>·</span>
                <span>{match.date}</span>
                <span>·</span>
                <span>{match.league}</span>
              </div>
            </div>

            <div className="flex items-center gap-3">
              <TeamBadge name={away.name} short={away.short} size="xl" logoUrl={data?.teams[1]?.logo_url} />
              <div className="flex min-w-0 flex-col gap-1.5">
                <p className="truncate text-lg font-semibold md:text-xl">{away.name}</p>
                <FormStrip form={away.form} label={away.name} />
              </div>
            </div>
          </div>
          <div className="flex flex-col gap-2 border-t bg-background/30 px-5 py-3 sm:flex-row sm:items-center sm:justify-between md:px-6">
            <p className="text-sm leading-relaxed text-muted-foreground text-pretty">{match.note}</p>
            {match.eligibility ? <EligibilityPill value={match.eligibility} /> : <StatusPill tone="neutral">Veri bekleniyor</StatusPill>}
          </div>
        </header>
        {fixture && data && fixture.status !== 'ertelendi' && <ArchiveLab archive={archiveModel} key={fixture.id} match={fixture} history={data.odds_history} size={size} venue={venue} changeSize={changeSize} changeVenue={changeVenue}/>}

        <div className="grid items-start gap-5 xl:grid-cols-[minmax(0,1.25fr)_minmax(0,1fr)]">
          <section aria-labelledby="markets-title" className="flex min-w-0 flex-col gap-3">
            <div>
              <h2 id="markets-title" className="text-sm font-semibold">
                Market değerlendirmeleri
              </h2>
              <p className="text-xs text-muted-foreground">
                Gol ve maç sonucu tahminleri yukarıdaki simülasyondan gelir. Diğer kartlar iki takımın geçmiş maçlarında görülen sıklıkları gösterir.
              </p>
            </div>
            {activeFixture && <ArchiveMarkets model={archiveModel.d} failed={archiveModel.failed} match={activeFixture} publications={publications}/>}
            <details open={!activeFixture} className="rounded-xl border p-3">
              <summary className="cursor-pointer text-xs font-medium">Maç öncesi kayıtlar · Ayrı model</summary>
              <div className="mt-3 grid gap-3 md:grid-cols-2">
              {data?.analysis ? data.analysis.cards.map((card) => (
                <article key={card.key} data-market={card.key} className="flex flex-col gap-3 rounded-xl border bg-card/80 p-4">
                  <div className="flex items-start justify-between gap-2">
                    <h3 className="text-sm font-semibold">{card.title}</h3>
                    <StatusPill tone={card.values ? 'neutral' : 'warning'}>{card.values ? 'Deneysel' : 'Yetersiz'}</StatusPill>
                  </div>
                  {card.prior && <p className="text-xs text-muted-foreground">
                    Orijinal alt / üst · {card.prior.map(p => '%' + (p*100).toFixed(2).replace('.', ',')).join(' / ')}
                    <br />Orijinal örnek sayısı kayıtlı değil. Aşağıdaki hesap R2 arşivinden.
                  </p>}
                  {card.values ? card.labels.map((label, i) => {
                    const pct = card.values![i] * 100
                    return <div key={label} className="flex flex-col gap-1">
                      <div className="flex justify-between text-xs">
                        <span>{label}</span><strong className="tabular font-mono">%{pct.toFixed(2).replace('.', ',')}</strong>
                      </div>
                      <Meter value={pct} tone="primary" label={label} />
                    </div>
                  }) : <p className="text-xs">Her takım için en az 5 doğrulanmış gözlem gerekiyor.</p>}
                  <div className="mt-auto flex flex-wrap gap-1.5 border-t pt-3">
                    <Tag>{card.model}</Tag>
                    <Tag>Ev / Dep · {card.samples.join(' / ')} maç</Tag>
                    <Tag>{!card.values ? 'Yetersiz' : Math.min(...card.samples) < 20 ? 'Sınırlı' : 'Tam örneklem'}</Tag>
                  </div>
                </article>
              )) : ANALYSIS_MARKETS.map((m) => {
                const value = match.markets[m.key] ?? null
                if (value === null) return m
                return {
                  ...m,
                  value,
                  model: match.model,
                  data: 'Deneysel',
                  desc: 'Maç öncesi kaydedilen deneysel olasılıklar.',
                }
              }).map((mk) => (
                <article key={mk.key} className="flex flex-col gap-3 rounded-xl border bg-card/80 p-4">
                  <div className="flex items-start justify-between gap-2">
                    <h3 className="text-sm font-semibold">{mk.title}</h3>
                    <StatusPill tone={'neutral'}>Güven: {mk.confidence}</StatusPill>
                  </div>
                  {mk.key === '1x2' ? (
                    <ProbabilityBar
                      segments={[
                        { label: '1', value: match.probs?.h ?? null },
                        { label: 'X', value: match.probs?.d ?? null },
                        { label: '2', value: match.probs?.a ?? null },
                      ]}
                    />
                  ) : (
                    <div className="flex flex-col gap-1.5">
                      <div className="flex items-baseline justify-between">
                        <span className="text-xs text-muted-foreground">{mk.valueLabel}</span>
                        <span className="tabular font-mono text-lg font-semibold">
                          {mk.value == null ? '—' : '%' + mk.value}
                        </span>
                      </div>
                      <Meter
                        value={mk.value}
                        tone={mk.confidence === 'Düşük' ? 'warning' : 'primary'}
                        label={`${mk.title} olasılığı`}
                      />
                    </div>
                  )}
                  <p className="text-xs leading-relaxed text-muted-foreground">{mk.desc}</p>
                  <div className="mt-auto flex flex-wrap gap-1.5 border-t pt-3">
                    <Tag>model: {mk.model}</Tag>
                    <Tag className={mk.data === 'Sınırlı' ? 'border-warning/30 text-warning' : ''}>
                      veri: {mk.data}
                    </Tag>
                  </div>
                </article>
              ))}
              </div>
            </details>
          </section>

          <div className="flex min-w-0 flex-col gap-5">
            <Panel aria-labelledby="cmp-title">
              <PanelHeader
                id="cmp-title"
                title="Takım karşılaştırması"
                description={`Son ${size} maç · ${samples?.map((s) => s.form.matches).join(' / ') ?? '—'} kayıt`}
                action={
                  <details className="relative text-xs">
                    <summary className="cursor-pointer text-primary">Filtreler</summary>
                    <div className="absolute right-0 z-20 max-h-72 w-72 overflow-auto rounded-xl border bg-card shadow-lg">
                      <div className="flex flex-wrap gap-2 p-3">
                        <Segmented
                          label="Örneklem"
                          value={size}
                          onChange={changeSize}
                          options={['5', '10', '20'].map((n) => ({ value: n, label: 'Son ' + n }))}
                        />
                        <Segmented
                          label="Saha"
                          value={venue}
                          onChange={changeVenue}
                          options={[
                            { value: 'all', label: 'Genel' },
                            { value: 'home', label: 'İç saha' },
                            { value: 'away', label: 'Deplasman' },
                          ]}
                        />
                        <details className="w-full text-xs">
                          <summary>Teknik istatistikler</summary>
                          {Object.keys(samples?.[0].metrics ?? {}).map((label) => (
                            <div key={label} className="flex justify-between border-b py-2">
                              <span>{label}</span>
                              {samples?.map((sample, i) => (
                                <span key={i}>
                                  {sample.metrics[label].average ?? '—'} ({sample.metrics[label].sample_size})
                                </span>
                              ))}
                            </div>
                          ))}
                        </details>
                      </div>
                    </div>
                  </details>
                }
              />
              <table className="w-full text-sm">
                <thead>
                  <tr className="border-b text-[11px] uppercase tracking-wider text-muted-foreground">
                    <th scope="col" className="px-4 py-2 text-left font-medium md:px-5">
                      {home.short}
                    </th>
                    <th scope="col" className="px-2 py-2 text-center font-medium">
                      Metrik
                    </th>
                    <th scope="col" className="px-4 py-2 text-right font-medium md:px-5">
                      {away.short}
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {comparison.map((c) => (
                    <tr key={c.label} className="border-b last:border-0">
                      <td
                        className={`tabular px-4 py-2.5 font-mono md:px-5 ${c.h != null && c.a != null && c.h > c.a ? 'text-primary' : ''}`}
                      >
                        {c.fmt(c.h)}
                      </td>
                      <td className="px-2 py-2.5 text-center text-xs text-muted-foreground">{c.label}</td>
                      <td
                        className={`tabular px-4 py-2.5 text-right font-mono md:px-5 ${c.h != null && c.a != null && c.a > c.h ? 'text-primary' : ''}`}
                      >
                        {c.fmt(c.a)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </Panel>
            {h2hMatch && !(fixture?.displayOnly && !fixture.leagueKey.startsWith("uefa.")) && <MatchH2HAnalysis key={match.id} match={h2hMatch} />}

            <Panel aria-labelledby="live-title">
              <PanelHeader id="live-title" title="İstatistiksel maç yorumu" description="Doğrulanmış takım profilleri · Kural tabanlı, harici AI yok" />
              <div className="space-y-3 p-4 text-sm">
                {data?.manifest && <p className="break-words text-xs text-muted-foreground" title={data.manifest}>
                  Güncel takım profili · {data.source} · {data.manifest.slice(0,12)}
                </p>}
                <div className="flex items-start gap-2 rounded-lg border bg-surface/50 p-3 text-xs leading-relaxed text-muted-foreground">
                  <Info className="mt-0.5 size-4 shrink-0 text-primary" aria-hidden="true"/>
                  <span>Güncel arşivden hesaplanan açıklamalar geçmişe dönük istatistiklerdir. Dondurulmuş tahminleri veya model ağırlıklarını değiştirmez.</span>
                </div>
                <div className="space-y-2" data-v73-insights="">
                  {refreshError && <p role="status">Teknik profil yenilenemedi. İlk rapor gösteriliyor.</p>}
                  {insights.map((item) => <article key={item.title} className={`rounded-lg border p-3 ${item.tone === 'warning' ? 'border-warning/30 bg-warning/5' : item.tone === 'positive' ? 'border-primary/30 bg-primary/5' : 'bg-surface/40'}`}>
                    <h3 className="mb-1 flex items-center gap-1.5 text-xs font-semibold"><ChartNoAxesCombined aria-hidden="true" className="size-3.5 shrink-0 text-primary"/>{item.title}</h3>
                    <p className="text-xs leading-relaxed text-muted-foreground">{item.text}</p>
                  </article>)}
                  {!insights.length && <p className="text-xs text-muted-foreground">Doğrulanmış takım profili bekleniyor.</p>}
                </div>
                {!!data?.analysis?.notes.length && <details className="rounded-lg border p-3 text-xs">
                  <summary className="cursor-pointer font-medium text-primary">Orijinal kayıtlı yorumlar</summary>
                  <div className="mt-2 space-y-2">{data.analysis.notes.map(note => <p key={note}>{note}</p>)}</div>
                </details>}
                {data?.analysis?.model_version && <div className="break-words text-xs text-muted-foreground">
                  <p title={data.analysis.model_sha256}>Model · {data.analysis.model_version}</p>
                  <p title={data.analysis.original_manifest}>Orijinal veri · {data.analysis.original_manifest?.slice(0, 12)}</p>
                  <p title={data.analysis.technical_manifest}>Dondurulmuş teknik analiz · R2 · {data.analysis.technical_manifest?.slice(0, 12)}</p>
                </div>}
                {data?.analysis ? <p className="text-xs text-muted-foreground">Kayıt · {new Date(data.analysis.created_at).toLocaleString('tr-TR', {timeZone:'Europe/Istanbul'})}</p>
                  : 'Ek maç öncesi kayıt bulunamadı.'}
              </div>
            </Panel>
          </div>
        </div>
      </div>
    </AnalysisProgress>
  )
}
