'use client'

import { useRouter } from 'next/navigation'

export function MatchPicker({ options }: { options: {href:string; label:string}[] }) {
  const router = useRouter()
  if (!options.length) return null
  return (
    <label className="flex w-full items-center gap-2 rounded-lg border bg-background text-foreground max-w-full py-0.5 pl-3 pr-1 text-xs sm:w-auto">
      <span className="shrink-0 text-foreground">Maç</span>
      <select
        value=""
        onChange={(e) => router.push(e.target.value)}
        className="h-8 min-w-0 flex-1 cursor-pointer rounded-md bg-transparent pr-1 font-medium focus:outline-none focus-visible:ring-2 focus-visible:ring-ring sm:w-64 [&>option]:bg-popover"
      >
        <option disabled value="">Analiz için maç seçin</option>
        {options.map((m) => (
          <option key={m.href} value={m.href}>
            {m.label}
          </option>
        ))}
      </select>
    </label>
  )
}
