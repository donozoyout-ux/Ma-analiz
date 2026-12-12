import { cn } from '@/lib/utils'

export function Panel({
  className,
  children,
  as: Tag = 'section',
  ...props
}: React.HTMLAttributes<HTMLElement> & { as?: 'section' | 'div' | 'article' | 'aside' }) {
  return (
    <Tag
      className={cn('min-w-0 rounded-xl border bg-card/80 shadow-[var(--panel-shadow)]', className)}
      {...props}
    >
      {children}
    </Tag>
  )
}

export function PanelHeader({
  title,
  description,
  action,
  className,
  id,
}: {
  title: string
  description?: string
  action?: React.ReactNode
  className?: string
  id?: string
}) {
  return (
    <div className={cn('flex flex-wrap items-start justify-between gap-3 border-b px-4 py-3 md:px-5', className)}>
      <div className="flex min-w-0 flex-col gap-0.5">
        <h2 id={id} className="text-sm font-semibold text-balance">
          {title}
        </h2>
        {description && <p className="text-xs leading-relaxed text-muted-foreground text-pretty">{description}</p>}
      </div>
      {action}
    </div>
  )
}

export function PageHeader({
  eyebrow,
  title,
  description,
  aside,
  children,
}: {
  eyebrow: string
  title: string
  description: string
  aside?: React.ReactNode
  children?: React.ReactNode
}) {
  return (
    <header className="pitch-lines relative overflow-hidden rounded-2xl border bg-surface">
      <div className="flex flex-col gap-4 p-5 md:flex-row md:items-end md:justify-between md:p-6">
        <div className="flex max-w-2xl flex-col gap-2">
          <p className="text-[11px] font-medium uppercase tracking-[0.14em] text-primary">{eyebrow}</p>
          <h1 className="text-2xl font-semibold tracking-tight text-balance md:text-[28px]">{title}</h1>
          <p className="text-sm leading-relaxed text-muted-foreground text-pretty">{description}</p>
        </div>
        {aside && <div className="flex flex-wrap items-center gap-2 md:justify-end">{aside}</div>}
      </div>
      {children && <div className="border-t bg-background/30 px-5 py-3 md:px-6">{children}</div>}
    </header>
  )
}
