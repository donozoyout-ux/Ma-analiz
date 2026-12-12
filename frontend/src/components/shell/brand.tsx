import Link from 'next/link'

export function BrandMark({ className = 'size-8' }: { className?: string }) {
  return (
    <span
      aria-hidden="true"
      className={`relative grid shrink-0 place-items-center rounded-lg border border-primary/30 bg-accent ${className}`}
    >
      <span className="absolute inset-x-1.5 top-1/2 h-px -translate-y-1/2 bg-primary/40" />
      <span className="size-3 rounded-full border-[1.5px] border-primary" />
    </span>
  )
}

export function Brand({ compact = false }: { compact?: boolean }) {
  return (
    <Link href="/" className="flex items-center gap-2.5 rounded-md focus-visible:ring-2 focus-visible:ring-ring">
      <BrandMark />
      <span className="flex flex-col leading-tight">
        <span className="text-sm font-semibold tracking-wide">MAÇ ANALİSTİ</span>
        {!compact && <span className="text-[11px] text-muted-foreground">Futbol veri ve analiz platformu</span>}
      </span>
    </Link>
  )
}
