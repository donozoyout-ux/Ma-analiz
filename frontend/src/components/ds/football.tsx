'use client'

import { useState } from 'react'
import { cn } from '@/lib/utils'
import type { FormResult } from '@/lib/data'

export function TeamBadge({ name, short, size = 'md', logoUrl }: { name: string; short: string; size?: 'sm' | 'md' | 'lg' | 'xl'; logoUrl?: string }) {
  const safe = logoUrl && /^https:\/\/sports\.bzzoiro\.com\/img\/team\/[1-9][0-9]{0,9}\/$/.test(logoUrl) ? logoUrl : undefined
  return <BadgeImage key={safe ?? 'initials'} name={name} short={short} size={size} src={safe} />
}

function BadgeImage({name, short, size, src}: {name:string; short:string; size:'sm'|'md'|'lg'|'xl';src?:string}) {
  const [failed, setFailed] = useState(false)
  const [loaded, setLoaded] = useState(false)
  return (
    <span
      aria-hidden="true"
      title={name}
      data-team-badge={size}
      className={cn(
        'relative grid shrink-0 place-items-center overflow-hidden rounded-lg border bg-muted font-mono font-semibold tracking-tight text-foreground',
        size === 'sm' && 'size-6 text-[9px]',
        size === 'md' && 'size-8 text-[10px]',
        size === 'lg' && 'size-12 text-sm',
        size === 'xl' && 'size-[60px] md:size-16 text-base',
      )}
    >
      {(!loaded || failed) && short}
      {src && !failed && <img src={src} alt="" loading="lazy" decoding="async" referrerPolicy="no-referrer" onLoad={e=>{if(e.currentTarget.naturalWidth<=1||e.currentTarget.naturalHeight<=1)setFailed(true);else setLoaded(true)}} onError={()=>setFailed(true)} className={cn('absolute inset-0 size-full object-contain p-1', !loaded && 'opacity-0')}/>}
    </span>
  )
}

const formClass: Record<FormResult, string> = {
  G: 'bg-primary/85 text-primary-foreground',
  B: 'bg-muted-foreground/40 text-foreground',
  M: 'bg-destructive/80 text-background',
}

export function FormStrip({ form, label }: { form: FormResult[]; label?: string }) {
  const text = form.map((f) => (f === 'G' ? 'Galibiyet' : f === 'B' ? 'Beraberlik' : 'Mağlubiyet')).join(', ')
  return (
    <span className="inline-flex items-center gap-0.5" role="img" aria-label={`${label ? label + ' ' : ''}son ${form.length} maç: ${text}`}>
      {(form.length?form:[null,null,null,null,null]).map((f, i) => (
        <span key={i} className={cn('grid size-4 place-items-center rounded-[3px] font-mono text-[9px] font-semibold', f?formClass[f]:'bg-muted')}>
          {f}
        </span>
      ))}
    </span>
  )
}

export function ProbabilityBar({
  segments,
  className,
}: {
  segments: { label: string; value: number | null }[]
  className?: string
}) {
  const shades = ['bg-primary', 'bg-muted-foreground/50', 'bg-foreground/80']
  return (
    <div className={cn('flex flex-col gap-1.5', className)}>
      <div data-bar className="flex h-1.5 overflow-hidden rounded-full bg-muted" role="img" aria-label={segments.map((s) => `${s.label} ${s.value==null?'—':'%'+s.value}`).join(', ')}>
        {segments.map((s, i) => (
          <span key={s.label} className={cn('h-full', shades[i % shades.length])} style={{ width: `${s.value??0}%` }} />
        ))}
      </div>
      <div className="flex justify-between gap-2 font-mono text-[11px] text-muted-foreground">
        {segments.map((s) => (
          <span key={s.label} className="tabular">
            <span className="text-foreground">{s.label}</span> {s.value==null?'—':s.value+'%'}
          </span>
        ))}
      </div>
    </div>
  )
}

export function Meter({ value, tone = 'primary', label }: { value: number | null; tone?: 'primary' | 'warning' | 'muted'; label?: string }) {
  return (
    <div
      className="h-1.5 w-full overflow-hidden rounded-full bg-muted"
      role="meter"
      aria-valuenow={value ?? undefined}
      aria-valuemin={0}
      aria-valuemax={100}
      aria-label={label}
    >
      <span
        data-bar
        className={cn(
          'block h-full rounded-full',
          tone === 'primary' && 'bg-primary',
          tone === 'warning' && 'bg-warning',
          tone === 'muted' && 'bg-muted-foreground/60',
        )}
        style={{ width: `${Math.min(100, Math.max(0, value ?? 0))}%` }}
      />
    </div>
  )
}

export function Sparkline({ values, className }: { values: number[]; className?: string }) {
  const max = Math.max(...values)
  if (!values.length) return <div className="h-8 w-full rounded bg-muted" aria-label="Veri bekleniyor"/>
  const min = Math.min(...values)
  const range = max - min || 1
  const pts = values
    .map((v, i) => `${(i / (values.length - 1)) * 100},${30 - ((v - min) / range) * 26 - 2}`)
    .join(' ')
  return (
    <svg viewBox="0 0 100 30" preserveAspectRatio="none" aria-hidden="true" className={cn('h-8 w-full', className)}>
      <polyline points={pts} fill="none" stroke="var(--primary)" strokeWidth="1.5" vectorEffect="non-scaling-stroke" strokeLinejoin="round" />
    </svg>
  )
}
