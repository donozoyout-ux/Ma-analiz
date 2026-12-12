import { AlertTriangle, Inbox, RotateCcw } from 'lucide-react'
import { cn } from '@/lib/utils'

function Ball({ delay }: { delay: string }) {
  return (
    <span className="flex flex-col items-center gap-1.5">
      <span className="ball-orbit relative grid size-5 place-items-center rounded-full border-[1.5px] border-primary bg-accent" style={{ animationDelay: delay }}>
        <span className="size-1.5 rotate-45 rounded-[1px] bg-primary" />
      </span>
      <span className="ball-shadow h-1 w-4 rounded-full bg-foreground/30" style={{ animationDelay: delay }} />
    </span>
  )
}

export function LoadingBalls() {
  return (
    <span className="flex items-end gap-3" aria-hidden="true">
      <Ball delay="0s" />
      <Ball delay="0.15s" />
      <Ball delay="0.3s" />
    </span>
  )
}

export function LoadingPanel({
  title = 'Günlük bülten hazırlanıyor',
  steps = ['Fikstür kaynakları okunuyor', 'Takım formları hesaplanıyor', 'Model çıktıları üretiliyor'],
  activeStep = 1,
  className,
}: {
  title?: string
  steps?: string[]
  activeStep?: number
  className?: string
}) {
  return (
    <div role="status" aria-live="polite" className={cn('flex flex-col items-center gap-5 px-6 py-10 text-center', className)}>
      <LoadingBalls />
      <div className="flex flex-col gap-1">
        <p className="text-sm font-semibold">{title}</p>
        <p className="text-xs text-muted-foreground">Veriler doğrulanmadan yayınlanmaz. Bu işlem genellikle kısa sürer.</p>
      </div>
      <ol className="flex w-full max-w-sm flex-col gap-1.5 text-left">
        {steps.map((s, i) => (
          <li key={s} className="flex items-center gap-2.5 rounded-lg border bg-background/40 px-3 py-2 text-xs">
            <span
              className={cn(
                'size-1.5 rounded-full',
                i < activeStep ? 'bg-primary' : i === activeStep ? 'animate-pulse bg-warning' : 'bg-muted-foreground/40',
              )}
            />
            <span className={cn(i > activeStep && 'text-muted-foreground')}>{s}</span>
            <span className="ml-auto font-mono text-[10px] text-muted-foreground">
              {i < activeStep ? 'tamam' : i === activeStep ? 'sürüyor' : 'sırada'}
            </span>
          </li>
        ))}
      </ol>
    </div>
  )
}

export function EmptyState({
  title,
  description,
  action,
}: {
  title: string
  description: string
  action?: React.ReactNode
}) {
  return (
    <div className="flex flex-col items-center gap-3 px-6 py-10 text-center">
      <span className="grid size-10 place-items-center rounded-xl border bg-muted text-muted-foreground">
        <Inbox className="size-5" aria-hidden="true" />
      </span>
      <div className="flex max-w-sm flex-col gap-1">
        <p className="text-sm font-semibold">{title}</p>
        <p className="text-xs leading-relaxed text-muted-foreground">{description}</p>
      </div>
      {action}
    </div>
  )
}

export function ErrorState({ title, description, onRetry }: { title: string; description: string; onRetry?: () => void }) {
  return (
    <div role="alert" className="flex flex-col items-center gap-3 px-6 py-10 text-center">
      <span className="grid size-10 place-items-center rounded-xl border border-destructive/30 bg-destructive/10 text-destructive">
        <AlertTriangle className="size-5" aria-hidden="true" />
      </span>
      <div className="flex max-w-sm flex-col gap-1">
        <p className="text-sm font-semibold">{title}</p>
        <p className="text-xs leading-relaxed text-muted-foreground">{description}</p>
      </div>
      {onRetry && (
        <button
          type="button"
          onClick={onRetry}
          className="inline-flex items-center gap-1.5 rounded-lg border bg-surface px-3 py-1.5 text-xs font-medium hover:bg-muted"
        >
          <RotateCcw className="size-3.5" aria-hidden="true" />
          Yeniden dene
        </button>
      )}
    </div>
  )
}
