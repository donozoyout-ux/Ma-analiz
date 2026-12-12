import { cn } from '@/lib/utils'

export type Tone = 'positive' | 'warning' | 'negative' | 'neutral' | 'info'

const toneClass: Record<Tone, string> = {
  positive: 'border-primary/25 bg-primary/10 text-primary',
  warning: 'border-warning/25 bg-warning/10 text-warning',
  negative: 'border-destructive/25 bg-destructive/10 text-destructive',
  neutral: 'border-border bg-muted/60 text-muted-foreground',
  info: 'border-foreground/15 bg-foreground/5 text-foreground',
}

const dotClass: Record<Tone, string> = {
  positive: 'bg-primary',
  warning: 'bg-warning',
  negative: 'bg-destructive',
  neutral: 'bg-muted-foreground',
  info: 'bg-foreground',
}

export function StatusPill({
  tone = 'neutral',
  children,
  dot = true,
  className,
}: {
  tone?: Tone
  children: React.ReactNode
  dot?: boolean
  className?: string
}) {
  return (
    <span
      className={cn(
        'inline-flex shrink-0 items-center gap-1.5 whitespace-nowrap rounded-md border px-2 py-0.5 text-[11px] font-medium',
        toneClass[tone],
        className,
      )}
    >
      {dot && <span aria-hidden="true" className={cn('size-1.5 rounded-full', dotClass[tone])} />}
      {children}
    </span>
  )
}

export function Tag({ children, className }: { children: React.ReactNode; className?: string }) {
  return (
    <span
      className={cn(
        'inline-flex shrink-0 items-center whitespace-nowrap rounded border bg-background/40 px-1.5 py-0.5 font-mono text-[10px] text-muted-foreground',
        className,
      )}
    >
      {children}
    </span>
  )
}

export function StatCard({
  label,
  value,
  hint,
  trend,
}: {
  label: string
  value: string
  hint?: string
  trend?: { value: string; tone: Tone }
}) {
  return (
    <div className="flex flex-col gap-2 rounded-xl border bg-card/80 p-4">
      <p className="text-xs text-muted-foreground">{label}</p>
      <div className="flex items-baseline justify-between gap-2">
        <p className="tabular text-2xl font-semibold tracking-tight">{value}</p>
        {trend && (
          <span
            className={cn(
              'tabular text-xs font-medium',
              trend.tone === 'positive' && 'text-primary',
              trend.tone === 'negative' && 'text-destructive',
              trend.tone === 'warning' && 'text-warning',
              (trend.tone === 'neutral' || trend.tone === 'info') && 'text-muted-foreground',
            )}
          >
            {trend.value}
          </span>
        )}
      </div>
      {hint && <p className="text-[11px] leading-relaxed text-muted-foreground">{hint}</p>}
    </div>
  )
}

export function StatGrid({ children, cols = 5 }: { children: React.ReactNode; cols?: 4 | 5 | 6 }) {
  return (
    <div
      className={cn(
        'grid grid-cols-2 gap-3',
        cols === 4 && 'lg:grid-cols-4',
        cols === 5 && 'md:grid-cols-3 xl:grid-cols-5',
        cols === 6 && 'md:grid-cols-3 xl:grid-cols-6',
      )}
    >
      {children}
    </div>
  )
}
