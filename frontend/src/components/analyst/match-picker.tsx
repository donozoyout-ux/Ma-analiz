'use client'

import { useRouter } from 'next/navigation'
import type { Match } from '@/lib/data'

export function MatchPicker({ value, matches:MATCHES }: { value: string; matches:Match[] }) {
  const router = useRouter()
  return (
    <label className="flex w-full items-center gap-2 rounded-lg border bg-background/60 py-0.5 pl-3 pr-1 text-xs sm:w-auto">
      <span className="shrink-0 text-muted-foreground">Maç</span>
      <select
        value={value}
        onChange={(e) => router.push(`/mac-analisti?mac=${encodeURIComponent(e.target.value)}${MATCHES.find(m=>m.id===e.target.value)?.day==="hafta"?"&week=1":""}`)}
        className="h-8 min-w-0 flex-1 cursor-pointer rounded-md bg-transparent pr-1 font-medium focus:outline-none focus-visible:ring-2 focus-visible:ring-ring sm:w-64 [&>option]:bg-popover"
      >
        {!value && <option value="">Maç seçin</option>}
        {MATCHES.map((m) => (
          <option key={m.id} value={m.id}>
            {m.date} {m.time} · {m.home.name} – {m.away.name}
          </option>
        ))}
      </select>
    </label>
  )
}
