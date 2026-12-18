import Link from 'next/link'
import { ArrowUpRight } from 'lucide-react'
import type { Eligibility, Match } from '@/lib/data'
import { FormStrip, ProbabilityBar, TeamBadge } from '@/components/ds/football'
import { StatusPill, Tag, type Tone } from '@/components/ds/status'

const eligibilityMap: Record<Eligibility, { label: string; tone: Tone }> = {
  uygun: { label: 'Analize uygun', tone: 'positive' },
  sinirli: { label: 'Sınırlı veri', tone: 'warning' },
  yetersiz: { label: 'Yetersiz veri', tone: 'negative' },
}

export function EligibilityPill({ value }: { value: Eligibility }) {
  const e = eligibilityMap[value]
  return <StatusPill tone={e.tone}>{e.label}</StatusPill>
}

export function MatchStatusLabel({ match }: { match: Match }) {
  if (match.liveScoreStatus === 'STALE' || match.liveScoreStatus === 'UNAVAILABLE')
    return <span className="text-xs text-muted-foreground" title="Son skor sorgusu güncel değil">{match.liveScoreStatus==='STALE'?'Son kayıt':'Skor bekleniyor'}</span>
  if (match.status === 'ertelendi') return <span className="text-xs text-muted-foreground">Ertelendi</span>
  if (match.status === 'canli')
    return (
      <span className="inline-flex items-center gap-1.5 font-mono text-xs font-medium text-primary">
        <span className="size-1.5 animate-pulse rounded-full bg-primary" />
        Canlı {match.minute!=null && match.minute+"′"}{match.liveScoreObservedAt && <span className="text-muted-foreground" title="Son sağlayıcı sorgusu">{new Date(match.liveScoreObservedAt).toLocaleTimeString("tr-TR",{timeZone:"Europe/Istanbul",hour:"2-digit",minute:"2-digit"})}</span>}
      </span>
    )
  if (match.status === 'tamamlandi') return <span className="font-mono text-xs text-muted-foreground">MS</span>
  return <span className="tabular font-mono text-xs text-foreground">{match.time}</span>
}

function TeamLine({ name, short, form, score, logoUrl }: { name: string; short: string; form: Match['home']['form']; score?: number; logoUrl?: string }) {
  return (
    <div className="flex items-center gap-2.5">
      <TeamBadge name={name} short={short} size="md" logoUrl={logoUrl} />
      <span className="min-w-0 flex-1 truncate text-sm font-medium">{name}</span>
      <FormStrip form={form} label={name} />
      {score !== undefined && <span data-match-score className="tabular w-5 text-right font-mono text-sm font-semibold">{score}</span>}
    </div>
  )
}

function average(values:(number|null)[],divisor=1){
  // -1 sentinel from backend = missing data, not zero; real 0 preserved
  const [a,b]=values
  if (a===null||b===null) return null
  if (a===0&&b===0) return "0.0"
  return ((a+b)/divisor).toLocaleString('tr-TR',{minimumFractionDigits:1,maximumFractionDigits:1})
}

export function MatchCard({ match, overview=false }: { match: Match; overview?:boolean }) {
  const corners=average(match.corners)
  const cards=average(match.cardAverages??[],2)
  const message=match.reportState==='pending'?'İstatistikler yükleniyor…':
    match.reportState==='failed'?'Maç raporu alınamadı':
    (!corners||!cards || corners.some(c=>c===null) && cards.some(c=>c===null))
      ? 'Yetersiz veri: takım başına 5+ maç istatistiği ölçülemedi'
      : null
  return (
    <article className="cursor-pointer flex flex-col gap-3 rounded-xl border bg-card/80 p-4 transition-colors hover:border-primary/30"
                    onClick={(event) => {
                      if (!(event.target as HTMLElement).closest('a,button')) event.currentTarget.querySelector('a')?.click()
                    }}>
      <div className="flex items-center justify-between gap-2">
        <div className="flex min-w-0 items-center gap-2">
          <MatchStatusLabel match={match} />
          <span aria-hidden="true" className="h-3 w-px bg-border" />
          <span className="truncate text-xs text-muted-foreground">{match.league}{match.displayOnly ? ' · Kaynak fikstürü' : match.experimental ? ' · Deneysel' : ''}</span>
        </div>
        <EligibilityPill value={match.eligibility} />
      </div>

      <div className="flex flex-col gap-2">
        <TeamLine {...match.home} score={match.score?.[0]} />
        <TeamLine {...match.away} score={match.score?.[1]} />
      </div>

      {overview && <div className="space-y-1 text-xs text-muted-foreground" aria-live="polite">
        {match.status==='canli'&&!match.score&&<p>Canlı skor bekleniyor</p>}
        {match.model==='Simülasyon' && <p>Maç öncesi simülasyon · 10.000 deneme</p>}
        {!match.probs && <p>{match.kickoff<=Date.now()?'Kayıtlı maç öncesi tahmin yok':'Model önizlemesi henüz yok'}</p>}
        {message && <p>{message}</p>}
      </div>}
      <ProbabilityBar
        segments={[
          { label: '1', value: match.probs?.h ?? null },
          { label: 'X', value: match.probs?.d ?? null },
          { label: '2', value: match.probs?.a ?? null },
        ]}
      />

      <div className="flex items-center justify-between gap-2 border-t pt-3">
        <div className="flex flex-wrap gap-1.5">
          <Tag>2.5Ü {match.over25==null?'—':match.over25+'%'}</Tag>
          <Tag>KG {match.btts==null?'—':match.btts+'%'}</Tag>
          <Tag>Ort. korner: {corners??'—'}</Tag>
          {overview && <Tag>Ort. kart: {cards??'—'}</Tag>}
        </div>
        <Link
          href={`/mac-analisti?mac=${encodeURIComponent(match.id)}${match.day==="hafta"?"&week=1":""}`}
          className="inline-flex shrink-0 items-center gap-1 text-xs font-medium text-primary hover:underline"
        >
          Analiz
          <ArrowUpRight className="size-3.5" aria-hidden="true" />
          <span className="sr-only">: {match.home.name} – {match.away.name}</span>
        </Link>
      </div>
    </article>
  )
}
