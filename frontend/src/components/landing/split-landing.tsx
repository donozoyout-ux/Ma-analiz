'use client'

import { homeLeagues } from './home-calendar'
import { useFeed, oddsRows } from '@/lib/data'
import Link from 'next/link'
import { useRouter } from 'next/navigation'
import { useState, type MouseEvent } from 'react'
import { ArrowRight } from 'lucide-react'
import { cn } from '@/lib/utils'
import { BrandMark } from '@/components/shell/brand'
import { ThemeToggle } from '@/components/shell/theme-toggle'
import { StatusPill } from '@/components/ds/status'

type Side = 'matches' | 'odds'

const EXPAND_MS = 650

export function SplitLanding() {
  const router = useRouter()
  const [chosen, setChosen] = useState<Side | null>(null)
  const [hovered, setHovered] = useState<Side | null>(null)

  function handleSelect(side: Side, href: string) {
    return (event: MouseEvent<HTMLAnchorElement>) => {
      if (event.metaKey || event.ctrlKey || event.shiftKey || event.button !== 0) return
      event.preventDefault()
      if (chosen) return
      if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
        router.push(href)
        return
      }
      setChosen(side)
      window.setTimeout(() => router.push(href), EXPAND_MS)
    }
  }

  return (
    <div className="relative flex h-dvh flex-col overflow-hidden bg-background md:flex-row">
      <header className="pointer-events-none absolute inset-x-0 top-0 z-20 flex items-center justify-between px-4 py-4 md:px-8">
        <div className="pointer-events-auto flex items-center gap-2.5">
          <BrandMark />
          <span className="text-sm font-semibold tracking-wide">MAÇ ANALİSTİ</span>
        </div>
        <div className="pointer-events-auto">
          <ThemeToggle />
        </div>
      </header>

      <nav aria-label="Liglere hızlı erişim" className="absolute inset-x-1 bottom-1 z-20 flex justify-center gap-0.5 sm:gap-2 md:bottom-auto md:top-4 md:inset-x-auto md:left-1/2 md:-translate-x-1/2">
        {Object.entries(homeLeagues).map(([key,name])=><Link key={key} href={'/genel-bakis?lig='+key}
          className="whitespace-nowrap rounded-full border bg-card px-1.5 py-2 text-[10px] font-medium hover:border-primary hover:text-primary sm:px-3 sm:text-xs">{name}</Link>)}
      </nav>

      <Half
        side="matches"
        chosen={chosen}
        hovered={hovered}
        onHover={setHovered}
        href="/genel-bakis"
        onSelect={handleSelect('matches', '/genel-bakis')}
        className="split-in-left seam-left border-b bg-background md:border-r md:border-b-0"
      >
        <MatchesContent />
      </Half>

      <Half
        side="odds"
        chosen={chosen}
        hovered={hovered}
        onHover={setHovered}
        href="/oran-analizi"
        onSelect={handleSelect('odds', '/oran-analizi')}
        className="split-in-right seam-right bg-card"
      >
        <OddsContent />
      </Half>

      <p
        className={cn(
          'pointer-events-none absolute inset-x-0 bottom-3 z-20 hidden text-center text-[11px] text-muted-foreground transition-opacity duration-300 md:block',
          chosen && 'opacity-0',
        )}
      >
        Model çıktıları istatistiksel değerlendirmedir; kesinlik içermez.
      </p>
    </div>
  )
}

function Half({
  side,
  chosen,
  hovered,
  onHover,
  href,
  onSelect,
  className,
  children,
}: {
  side: Side
  chosen: Side | null
  hovered: Side | null
  onHover: (side: Side | null) => void
  href: string
  onSelect: (event: MouseEvent<HTMLAnchorElement>) => void
  className?: string
  children: React.ReactNode
}) {
  const isChosen = chosen === side
  const isOther = chosen !== null && !isChosen
  const isHovered = !chosen && hovered === side

  return (
    <Link
      href={href}
      onClick={onSelect}
      onPointerEnter={(event) => event.pointerType === 'mouse' && onHover(side)}
      onPointerLeave={() => onHover(null)}
      onFocus={() => onHover(side)}
      onBlur={() => onHover(null)}
      data-hovered={isHovered || undefined}
      aria-label={side === 'matches' ? 'Maç Analizleri platformuna gir' : 'Oran Analizi modülünü incele'}
      className={cn(
        'group relative flex min-h-0 basis-0 grow overflow-hidden outline-none',
        'transition-[flex-grow,opacity] duration-700 ease-[cubic-bezier(0.22,1,0.36,1)]',
        'focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring',
        isHovered && 'md:grow-[1.35]',
        isChosen && 'grow-[40]',
        isOther && 'grow-0 opacity-0',
        className,
      )}
    >
      <div
        className={cn(
          'flex w-full items-center justify-center px-5 pt-16 pb-6 transition-opacity duration-300 md:px-10 lg:px-16',
          isChosen && 'opacity-0',
        )}
      >
        {children}
      </div>
    </Link>
  )
}

function MatchesContent() {
  const { today, loaded } = useFeed()
  const PREVIEW_MATCHES = Array.from({length:3}, (_,i) => today[i])
  return (
    <div className="flex w-full max-w-md flex-col gap-5">
      <div className="landing-rise flex" style={{ '--d': '200ms' } as React.CSSProperties}>
        <StatusPill tone={loaded?"positive":"neutral"}>{loaded ? `Canlı ${today.filter(m=>m.status==='canli').length} · bugün ${today.length} maç` : 'Canlı · Veri bekleniyor'}</StatusPill>
      </div>

      <div className="flex flex-col gap-2">
        <h2
          className="landing-rise text-4xl font-semibold tracking-tight text-balance md:text-5xl lg:text-6xl"
          style={{ '--d': '280ms' } as React.CSSProperties}
        >
          Maç Analizleri
        </h2>
        <p
          className="landing-rise max-w-sm text-sm leading-relaxed text-pretty text-muted-foreground md:text-base"
          style={{ '--d': '360ms' } as React.CSSProperties}
        >
          Günlük bülten, model olasılıkları, şeffaf tahmin performansı ve doğrulanmış veri arşivi.
        </p>
      </div>

      <ul
        className="landing-rise hidden flex-col overflow-hidden rounded-xl border bg-card sm:flex"
        style={{ '--d': '440ms' } as React.CSSProperties}
        aria-label="Bugünün maçlarından örnekler"
      >
        {PREVIEW_MATCHES.map((m, i) => (
          <li key={m?.id ?? i} className="flex flex-col gap-2 border-b px-4 py-3 last:border-b-0">
            <div className="flex items-center justify-between text-xs">
              <span className="flex items-center gap-2">
                <span className="font-mono text-foreground">{m?.time ?? '—'}</span>
                <span className="text-muted-foreground">{m?.league ?? 'Veri bekleniyor'}</span>
              </span>
              <span className="font-mono text-[11px] font-semibold tracking-wide">
                {m?.home.short ?? '—'} <span className="text-muted-foreground">–</span> {m?.away.short ?? '—'}
              </span>
            </div>
            <div className="flex h-1.5 gap-0.5 overflow-hidden rounded-full">
              {!m?.probs ? <span aria-label="Olasılık bekleniyor" className="block w-full rounded-full bg-muted motion-safe:animate-pulse"/> : Object.values(m.probs).map((value, j) => (
                <span
                  key={j}
                  className={cn(
                    'landing-bar h-full',
                    j === 0 && 'bg-primary',
                    j === 1 && 'bg-muted-foreground/40',
                    j === 2 && 'bg-foreground/70',
                  )}
                  style={{ width: `${value}%`, '--d': `${560 + i * 90 + j * 40}ms` } as React.CSSProperties}
                />
              ))}
            </div>
          </li>
        ))}
      </ul>

      <span
        className="landing-rise inline-flex w-fit items-center gap-2 rounded-lg bg-primary px-4 py-2.5 text-sm font-semibold text-primary-foreground transition-colors group-hover:bg-primary/90"
        style={{ '--d': '520ms' } as React.CSSProperties}
      >
        Platforma gir
        <ArrowRight className="size-4 transition-transform duration-300 group-hover:translate-x-1" aria-hidden="true" />
      </span>
    </div>
  )
}

function OddsContent() {
  const TICKER_ROWS = oddsRows(useFeed().today, 6, true)
  const rows = [...TICKER_ROWS, ...TICKER_ROWS]

  return (
    <div className="flex w-full max-w-md flex-col gap-5">
      <div className="landing-rise flex" style={{ '--d': '300ms' } as React.CSSProperties}>
        <StatusPill tone="warning">
          <span className="soft-pulse">Deneysel</span>
        </StatusPill>
      </div>

      <div className="flex flex-col gap-2">
        <h2
          className="landing-rise text-4xl font-semibold tracking-tight text-balance md:text-5xl lg:text-6xl"
          style={{ '--d': '380ms' } as React.CSSProperties}
        >
          Oran Analizi
        </h2>
        <p
          className="landing-rise max-w-sm text-sm leading-relaxed text-pretty text-muted-foreground md:text-base"
          style={{ '--d': '460ms' } as React.CSSProperties}
        >
          Maç öncesi tahminlerden hesaplanan teorik oranlar. Piyasa verisi mevcut değil.
        </p>
      </div>

      <div
        className="landing-rise hidden overflow-hidden rounded-xl border bg-background sm:block"
        style={{ '--d': '540ms' } as React.CSSProperties}
        aria-hidden="true"
      >
        <div className="flex items-center justify-between border-b px-4 py-2 text-[10px] font-medium tracking-wider text-muted-foreground uppercase">
          <span>Maç · market</span>
          <span className="flex gap-6">
            <span>Piyasa</span>
            <span>Teorik</span>
          </span>
        </div>
        <div className="ticker-mask h-36 overflow-hidden">
          <ul className="ticker flex flex-col">
            {rows.map((r, i) => {
              const diff = r.model_p!=null && r.market_p!=null ? r.model_p-r.market_p : null
              return (
                <li key={i} className="flex items-center justify-between border-b px-4 py-2.5 text-xs">
                  <span className="flex flex-col">
                    <span className="font-mono font-semibold">{r.match}</span>
                    <span className="text-muted-foreground">{r.market}</span>
                  </span>
                  <span className="flex items-center gap-4 font-mono tabular-nums">
                    <span className="w-8 text-right text-muted-foreground">{r.market_p ?? '—'}</span>
                    <span className="w-8 text-right">{r.model_p ?? '—'}</span>
                    <span
                      className={cn(
                        'w-8 text-right text-[11px]',
                        diff!==null && diff > 0 ? 'text-primary' : diff!==null && diff < 0 ? 'text-warning' : 'text-muted-foreground',
                      )}
                    >
                      {diff==null?'—':diff>0?`+${diff}`:diff}
                    </span>
                  </span>
                </li>
              )
            })}
          </ul>
        </div>
      </div>

      <span
        className="landing-rise inline-flex w-fit items-center gap-2 rounded-lg border bg-background px-4 py-2.5 text-sm font-semibold transition-colors group-hover:border-warning/50"
        style={{ '--d': '620ms' } as React.CSSProperties}
      >
        Oranları incele
        <ArrowRight className="size-4 transition-transform duration-300 group-hover:translate-x-1" aria-hidden="true" />
      </span>
    </div>
  )
}
