'use client'

import Link from 'next/link'
import { useMemo, useState } from 'react'
import { type Match, type DayBucket } from '@/lib/data'
import { Panel } from '@/components/ds/panel'
import { Segmented, SelectField } from '@/components/ds/segmented'
import { EmptyState } from '@/components/ds/states'
import { FormStrip, TeamBadge } from '@/components/ds/football'
import { EligibilityPill, FeaturedPick, MatchCard, MatchStatusLabel } from './match-parts'

const ALL = 'Tümü'

export function MatchCenter({ matches: MATCHES, onWeek }: { matches: Match[]; onWeek: () => void }) {
  const [day, setDay] = useState<DayBucket>('bugun')
  const search =
    typeof window === 'undefined'
      ? ''
      : (new URLSearchParams(location.search).get('q')?.toLocaleLowerCase('tr') ?? '')
  const [league, setLeague] = useState(ALL)
  const [onlyEligible, setOnlyEligible] = useState(false)
  const [view, setView] = useState<'tablo' | 'kart'>('tablo')

  const leagues = useMemo(() => [ALL, ...Array.from(new Set(MATCHES.map((m) => m.league)))], [MATCHES])
  const rows = MATCHES.filter(
    (m) =>
      (day === 'hafta' ? m.day !== 'arsiv' : m.day === day) &&
      (!search || (m.home.name + ' ' + m.away.name + ' ' + m.league).toLocaleLowerCase('tr').includes(search)) &&
      (league === ALL || m.league === league) &&
      (!onlyEligible || m.eligibility === 'uygun'),
  ).sort(
    (a, b) =>
      (day === 'arsiv' ? b.iso.localeCompare(a.iso) : a.iso.localeCompare(b.iso)) || a.time.localeCompare(b.time),
  )

  return (
    <Panel>
      <div className="flex flex-col gap-3 border-b px-4 py-3 md:px-5 lg:flex-row lg:items-center lg:justify-between">
        <div className="no-scrollbar flex items-center gap-2 overflow-x-auto">
          <Segmented
            label="Gün"
            value={day}
            onChange={(v) => {
              setDay(v)
              if (v === 'hafta') onWeek()
            }}
            options={[
              { value: 'bugun', label: 'Bugün' },
              { value: 'yarin', label: 'Yarın' },
              { value: 'hafta', label: 'Bu hafta' },
              { value: 'arsiv', label: 'Arşiv' },
            ]}
          />
          <SelectField label="Lig" value={league} onChange={setLeague} options={leagues} />
          <label className="flex shrink-0 cursor-pointer items-center gap-2 rounded-lg border bg-background/50 px-3 py-1.5 text-xs">
            <input
              type="checkbox"
              checked={onlyEligible}
              onChange={(e) => setOnlyEligible(e.target.checked)}
              className="size-3.5 accent-[var(--primary)]"
            />
            Yalnızca uygun
          </label>
        </div>
        <div className="flex items-center justify-between gap-3">
          <span className="tabular text-xs text-muted-foreground">{rows.length} maç</span>
          <div className="hidden md:block">
            <Segmented
              label="Görünüm"
              size="sm"
              value={view}
              onChange={setView}
              options={[
                { value: 'tablo', label: 'Tablo' },
                { value: 'kart', label: 'Kart' },
              ]}
            />
          </div>
        </div>
      </div>

      {rows.length === 0 ? (
        <EmptyState
          title="Bu filtreyle maç bulunamadı"
          description="Seçili gün ve lig için yayınlanmış fikstür yok. Lig filtresini sıfırlayabilir veya başka bir gün seçebilirsin."
          action={
            <button
              type="button"
              onClick={() => {
                setLeague(ALL)
                setOnlyEligible(false)
              }}
              className="rounded-lg border bg-surface px-3 py-1.5 text-xs font-medium hover:bg-muted"
            >
              Filtreleri sıfırla
            </button>
          }
        />
      ) : (
        <>
          <div className={view === 'kart' ? 'hidden' : 'scroll-thin relative hidden overflow-x-auto md:block'}>
            <table className="w-full min-w-[900px] text-sm">
              <thead>
                <tr className="border-b text-left text-[11px] uppercase tracking-wider text-muted-foreground">
                  <th scope="col" className="w-16 px-5 py-2.5 font-medium">
                    Saat
                  </th>
                  <th scope="col" className="px-3 py-2.5 font-medium">
                    Maç
                  </th>
                  <th scope="col" className="px-3 py-2.5 font-medium">
                    Form
                  </th>
                  <th scope="col" className="px-3 py-2.5 text-right font-medium">
                    1 · X · 2
                  </th>
                  <th scope="col" className="px-3 py-2.5 text-right font-medium">
                    2.5 Ü
                  </th>
                  <th scope="col" className="px-3 py-2.5 text-right font-medium">
                    KG
                  </th>
                  <th scope="col" className="px-3 py-2.5 font-medium">
                    Veri
                  </th>
                  <th scope="col" className="px-5 py-2.5 text-right font-medium">
                    <span className="sr-only">Eylem</span>
                  </th>
                </tr>
              </thead>
              <tbody>
                {rows.map((m) => (
                  <tr data-fixture-id={m.id} key={m.id} className="cursor-pointer border-b last:border-0 hover:bg-muted/30"
                    onClick={(event) => {
                      if (!(event.target as HTMLElement).closest('a,button')) event.currentTarget.querySelector('a')?.click()
                    }}>
                    <td className="px-5 py-3 align-middle">
                      <MatchStatusLabel match={m} />
                    </td>
                    <td className="px-3 py-3">
                      <div className="flex flex-col gap-1.5">
                        {[m.home, m.away].map((t, i) => (
                          <div key={t.short} className="flex items-center gap-2">
                            <TeamBadge name={t.name} short={t.short} size="sm" logoUrl={t.logoUrl} />
                            <span className="font-medium">{t.name}</span>
                            {m.score && (
                              <span className="tabular ml-auto pr-4 font-mono font-semibold">{m.score[i]}</span>
                            )}
                          </div>
                        ))}
                        <span className="text-[11px] text-muted-foreground">
                          {m.league} · {m.country}{m.experimental && ' · Deneysel'}
                        </span>
                      </div>
                    </td>
                    <td className="px-3 py-3">
                      <div className="flex flex-col gap-2">
                        <FormStrip form={m.home.form} label={m.home.name} />
                        <FormStrip form={m.away.form} label={m.away.name} />
                      </div>
                    </td>
                    <td className="tabular px-3 py-3 text-right font-mono text-xs">
                      <span className="text-foreground">{m.probs?.h ?? '—'}</span>
                      <span className="text-muted-foreground"> · {m.probs?.d ?? '—'} · </span>
                      <span className="text-foreground">{m.probs?.a ?? '—'}</span>
                    </td>
                    <td className="tabular px-3 py-3 text-right font-mono text-xs">
                      {m.over25 == null ? '—' : m.over25 + '%'}
                    </td>
                    <td className="tabular px-3 py-3 text-right font-mono text-xs">
                      {m.btts == null ? '—' : m.btts + '%'}
                    </td>
                    <td className="px-3 py-3">
                      <EligibilityPill value={m.eligibility} />
                      <FeaturedPick match={m} />
                    </td>
                    <td className="px-5 py-3 text-right">
                      <Link
                        href={`/mac-analisti?mac=${encodeURIComponent(m.id)}${m.day === 'hafta' ? '&week=1' : ''}`}
                        className="rounded-lg border bg-surface px-2.5 py-1 text-xs font-medium hover:border-primary/40 hover:text-primary"
                      >
                        Analiz
                        <span className="sr-only">
                          : {m.home.name} – {m.away.name}
                        </span>
                      </Link>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          <div
            className={
              view === 'kart' ? 'grid gap-3 p-4 md:grid-cols-2 md:p-5 xl:grid-cols-3' : 'grid gap-3 p-4 md:hidden'
            }
          >
            {rows.map((m) => (
              <MatchCard key={m.id} match={m} />
            ))}
          </div>
        </>
      )}
    </Panel>
  )
}
