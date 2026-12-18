'use client'

import { useFeed, dayKey, type Match } from '@/lib/data'
import Link from 'next/link'
import { useRouter } from 'next/navigation'
import { validSummary } from '@/lib/odds-list'
import { marketSnapshot, MARKET_FIELDS } from '@/lib/odds-history'
import type { Projection } from '@/lib/virtual-wallet'
import { useEffect, useState, type MouseEvent } from 'react'
import { ArrowRight } from 'lucide-react'
import { cn } from '@/lib/utils'
import { BrandMark } from '@/components/shell/brand'
import { ThemeToggle } from '@/components/shell/theme-toggle'
import { StatusPill } from '@/components/ds/status'

type Side = 'matches' | 'odds'

const EXPAND_MS = 650

export function SplitLanding() {
  const router = useRouter()
  const {today,loaded,failed}=useFeed()
  const [models,setModels]=useState<Projection[]>([])
  const day=dayKey()
  useEffect(()=>{
    const controller=new AbortController()
    fetch('/api/v1/coupon-models?day='+day,{cache:'no-store',signal:AbortSignal.any([controller.signal,AbortSignal.timeout(65000)])})
      .then(r=>r.ok?r.json():null).then(body=>{if(Array.isArray(body?.items))setModels(body.items)})
      .catch(()=>{})
    return ()=>controller.abort()
  },[day])
  const matches=today.map(m=>preview(m,models)).sort((a,b)=>b.rank-a.rank||a.kickoff-b.kickoff)
  const empty=failed?'Bülten alınamadı':loaded?'Bugün için eşleşen kayıt yok':'Günlük bülten yükleniyor…' 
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
    <div className="relative flex min-h-dvh flex-col overflow-x-hidden bg-background md:flex-row">
      <header className="pointer-events-none absolute inset-x-0 top-0 z-20 flex items-center justify-between px-4 py-4 md:px-8">
        <div className="pointer-events-auto flex items-center gap-2.5">
          <BrandMark />
          <span className="text-sm font-semibold tracking-wide">MAÇ ANALİSTİ</span>
        </div>
        <div className="pointer-events-auto">
          <ThemeToggle />
        </div>
      </header>

      <Half
        side="matches"
        chosen={chosen}
        hovered={hovered}
        onHover={setHovered}
        href="/genel-bakis"
        onSelect={handleSelect('matches', '/genel-bakis')}
        className="split-in-left seam-left border-b bg-background md:border-r md:border-b-0"
      >
        <MatchesContent today={matches} loaded={loaded} empty={empty}/>
      </Half>

      <Half
        side="odds"
        chosen={chosen}
        hovered={hovered}
        onHover={setHovered}
        href="/oran-analizi/maclar"
        onSelect={handleSelect('odds', '/oran-analizi/maclar')}
        className="split-in-right seam-right bg-card"
      >
        <OddsContent today={matches} empty={empty}/>
      </Half>

      <p
        className={cn(
          'pointer-events-none absolute inset-x-0 bottom-3 z-20 hidden text-center text-[11px] text-muted-foreground transition-opacity duration-300 md:block',
          chosen && 'opacity-0',
        )}
      >
        Piyasa yüzdeleri marjdan arındırılmıştır. Fark yüzde puanıdır.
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
        'group relative flex min-h-[460px] basis-auto grow md:basis-0 md:min-h-[600px] overflow-hidden outline-none',
        'transition-[flex-grow,opacity] duration-700 ease-[cubic-bezier(0.22,1,0.36,1)]',
        'focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring',

        isChosen && 'grow-[40]',
        isOther && 'grow-0 opacity-0',
        className,
      )}
    >
      <div
        className={cn(
          'flex w-full items-center justify-center px-5 pt-16 pb-8 transition-opacity duration-300 md:px-8 lg:px-12',
          isChosen && 'opacity-0',
        )}
      >
        {children}
      </div>
    </Link>
  )
}

function preview(m:Match,models:Projection[]){
  const future=m.status==='yaklasan'&&m.kickoff>Date.now()
  const matched=models.filter(v=>v.id===m.id)
  const model=matched[0]
  const sim=matched.length===1&&future&&model.home===m.home.name&&model.away===m.away.name&&
    model.league===m.leagueKey&&Date.parse(model.kickoff)===m.kickoff&&model.sample.length===2&&
    Math.min(...model.sample)>=5?model.simulation:null
  const trials=sim?.trials===10000&&sim.outcomes.length===3&&sim.outcomes.reduce((a,b)=>a+b,0)===10000&&
    [...sim.outcomes,sim.btts,sim.over25].every(v=>Number.isInteger(v)&&v>=0&&v<=10000)?sim:null
  const probs=m.probs?Object.values(m.probs):trials?.outcomes.map(n=>Math.round(n/100))
  const quote=validSummary(m.oddsSummary,m.kickoff)
  const odds=(key:string)=>quote?marketSnapshot([quote.latest],key,MARKET_FIELDS[key].labels)?.normalized:null
  const ms=odds('1x2')
  const bars=probs??ms?.map(p=>Math.round(100*p))
  const comparisons=[
    ['1X2 · Ev',ms?.[0],probs?.[0]],
    ['2,5 Üst',odds('o25')?.[1],m.over25??(trials?Math.round(trials.over25/100):null)],
    ['KG Var',odds('btts')?.[1],m.btts??(trials?Math.round(trials.btts/100):null)],
  ] as const
  const rows=comparisons.flatMap(([market,p,v])=>p==null||v==null?[]:[{
    match:m.home.short+' – '+m.away.short,market,market_p:Math.round(100*p),model_p:v}])
  return {...m,bars,source:probs?'Model':'Piyasa',rows,rank:(future?4:0)+(rows.length?3:probs?2:bars?1:0)}
}
type Preview=ReturnType<typeof preview>

function MatchesContent({today,loaded,empty}:{today:Preview[];loaded:boolean;empty:string}) {
  const PREVIEW_MATCHES=today.slice(0,3)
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
        className="landing-rise flex flex-col overflow-hidden rounded-2xl border bg-card"
        style={{ '--d': '440ms' } as React.CSSProperties}
        aria-label="Bugünün maçlarından örnekler"
      >
        {!today.length&&<li className="p-4 text-xs text-muted-foreground">{empty}</li>}
        {PREVIEW_MATCHES.map((m, i) => (
          <li key={m?.id ?? i} className="flex flex-col gap-2 border-b px-4 py-3 last:border-b-0">
            <div className="flex items-center justify-between text-xs">
              <span className="flex items-center gap-2">
                <span className="font-mono text-foreground">{m?.time ?? '—'}</span>
                <span className="text-muted-foreground">{m.league}{m.bars?' · '+m.source:''}</span>
              </span>
              <span className="font-mono text-[11px] font-semibold tracking-wide">
                {m?.home.short ?? '—'} <span className="text-muted-foreground">–</span> {m?.away.short ?? '—'}
              </span>
            </div>
            <div className="flex h-1.5 gap-0.5 overflow-hidden rounded-full">
              {!m.bars ? <span className="text-[10px] leading-none text-muted-foreground">{m.score?.join(' – ')??'Fikstür'}</span> : m.bars.map((value, j) => (
                <span
                  key={j}
                  className={cn(
                    'landing-bar h-full',
                    j === 0 && 'bg-primary',
                    j === 1 && 'bg-muted-foreground/40',
                    j === 2 && 'bg-foreground/70',
                  )}
                  title={["Ev","Beraberlik","Dep."][j]+" %"+value} style={{ flexGrow:value, width: 0, '--d': `${560 + i * 90 + j * 40}ms` } as React.CSSProperties}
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

function OddsContent({today,empty}:{today:Preview[];empty:string}) {
  const rows=[0,1,2].flatMap(i=>today.flatMap(m=>m.rows[i]?[m.rows[i]]:[])).slice(0,3)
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
          Piyasa oranlarından hesaplanan olasılıkları modelle karşılaştır, değişimleri zaman içinde izle.
        </p>
      </div>

      <div
        className="landing-rise overflow-hidden rounded-2xl border bg-background"
        style={{ '--d': '540ms' } as React.CSSProperties}
        aria-label="Piyasa ve model olasılıkları"
      >
        <div className="flex items-center justify-between border-b px-4 py-2 text-[10px] font-medium tracking-wider text-muted-foreground uppercase">
          <span>Maç · market</span>
          <span className="flex gap-4">
            <span>Piyasa</span>
            <span>Model</span><span>Fark</span>
          </span>
        </div>
        <div className="overflow-hidden">
          <ul className="flex flex-col">
            {!rows.length&&<li className="p-4 text-xs text-muted-foreground">{today.length?'Piyasa ve model eşleşmeleri henüz hazır değil.':empty}</li>}
            {rows.map((r, i) => {
              const diff = r.model_p!=null && r.market_p!=null ? r.model_p-r.market_p : null
              return (
                <li key={i} className="flex items-center justify-between border-b px-4 py-2.5 text-xs last:border-b-0">
                  <span className="flex flex-col">
                    <span className="font-mono font-semibold">{r.match}</span>
                    <span className="text-muted-foreground">{r.market}</span>
                  </span>
                  <span className="flex items-center gap-4 font-mono tabular-nums">
                    <span className="w-8 text-right text-muted-foreground">%{r.market_p}</span>
                    <span className="w-8 text-right">%{r.model_p}</span>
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
