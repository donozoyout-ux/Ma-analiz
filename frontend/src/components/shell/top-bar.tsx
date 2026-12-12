'use client'
import { useEffect, useRef } from 'react'
import { useFeed } from '@/lib/data'
import { Bell, Search } from 'lucide-react'
import { Brand } from './brand'
import { ThemeToggle } from './theme-toggle'
import { TopNav } from './top-nav'

export function TopBar() {
  const search = useRef<HTMLInputElement>(null)
  useEffect(() => {
    function focus(event: KeyboardEvent) {
      if (
        event.key === '/' &&
        !(event.target instanceof HTMLInputElement || event.target instanceof HTMLTextAreaElement)
      ) {
        event.preventDefault()
        search.current?.focus()
      }
    }
    window.addEventListener('keydown', focus)
    return () => window.removeEventListener('keydown', focus)
  }, [])
  const { date, updated } = useFeed()
  return (
    <header className="sticky top-0 z-30 border-b bg-background/85 backdrop-blur-md">
      <div className="mx-auto flex h-16 max-w-[1440px] items-center gap-4 px-4 md:px-6 lg:px-8">
        <div className="md:hidden">
          <Brand compact />
        </div>
        <div className="hidden md:block">
          <Brand />
        </div>

        <label className="relative mx-auto hidden w-full max-w-md md:block">
          <span className="sr-only">Takım, lig veya maç ara</span>
          <Search
            aria-hidden="true"
            className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-muted-foreground"
          />
          <input
            ref={search}
            type="search"
            onKeyDown={(e) => {
              if (e.key === 'Enter') location.assign('/mac-merkezi?q=' + encodeURIComponent(e.currentTarget.value))
            }}
            placeholder="Takım, lig veya maç ara"
            className="h-9 w-full rounded-lg border bg-surface pl-9 pr-12 text-sm transition-colors placeholder:text-muted-foreground hover:border-primary/30 focus:outline-none focus-visible:ring-2 focus-visible:ring-ring"
          />
          <kbd className="pointer-events-none absolute right-2.5 top-1/2 -translate-y-1/2 rounded border bg-muted px-1.5 font-mono text-[10px] text-muted-foreground">
            /
          </kbd>
        </label>

        <div className="ml-auto flex items-center gap-2 md:ml-0">
          <div className="hidden items-center gap-3 rounded-lg border bg-surface px-3 py-1.5 text-xs xl:flex">
            <span className="text-muted-foreground">{date}</span>
            <span aria-hidden="true" className="h-3 w-px bg-border" />
            <span className="flex items-center gap-1.5">
              <span className="relative flex size-1.5">
                <span className="absolute inset-0 animate-ping rounded-full bg-primary/70 motion-reduce:hidden" />
                <span className="relative size-1.5 rounded-full bg-primary" />
              </span>
              Son güncelleme {updated}
            </span>
          </div>
          <span className="hidden rounded-md border border-warning/30 bg-warning/10 px-2 py-1 text-[11px] font-medium text-warning sm:inline">
            Salt okunur
          </span>
          <ThemeToggle />
          <button
            type="button"
            aria-label="Bildirimler"
            onClick={() => location.assign('/sistem')}
            className="relative grid size-9 place-items-center rounded-lg border bg-surface text-muted-foreground transition-colors hover:text-foreground"
          >
            <Bell className="size-4" />
            <span aria-hidden="true" className="absolute right-2 top-2 size-1.5 rounded-full bg-primary" />
          </button>
          <span
            aria-label="Kullanıcı: Analist"
            className="grid size-9 place-items-center rounded-lg border bg-muted text-xs font-semibold"
          >
            MA
          </span>
        </div>
      </div>
      <TopNav />
    </header>
  )
}
