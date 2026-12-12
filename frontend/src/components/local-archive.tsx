"use client"

import Link from "next/link"
import { useRouter } from "next/navigation"
import { useEffect, useState } from "react"
import { AnalysisProgress } from "./analysis-progress"
import { Panel } from "./ds/panel"
import { formatMatchTime } from "@/lib/matches"

const base = "/api/v1/local-archive"
const leagues: Record<string,string> = {
  "es.1":"La Liga", "en.pl":"Premier League", "de.bl1":"Bundesliga",
  "fr.1":"Ligue 1", "it.1":"Serie A", "be.1":"Pro League", "tr.1":"Süper Lig"
}
type Match = {id:string, league:string, date:string, home_team:string, away_team:string,
  regulation:number[], kickoff_utc:string|null}
type Partition = {league:string, season:string, blocked?:boolean, counts:Record<string,number>,
  sha256:string, updated:string}
type Listing = {items:Match[], total:number, partitions:Partition[], manifest:string}
type Metric = {average:number|null, total:number|null, sample_size:number}
type Sample = {form:{matches:number,wins:number,draws:number,losses:number},metrics:Record<string,Metric>}
type Result = {id:string, day:string, teams:{name:string,samples:Record<string,Sample>}[]}

function useArchive<T>(path:string) {
  const [attempt,retry] = useState(0)
  const [state,set] = useState<{key:string,data?:T,error?:string}>()
  const key = path + "#" + attempt
  useEffect(() => {
    if (!["localhost","127.0.0.1"].includes(location.hostname)) {
      set({key,error:"Yerel arşiv bu sunucuda kullanılamıyor"})
      return
    }
    const controller = new AbortController()
    const signal = AbortSignal.any([controller.signal,AbortSignal.timeout(15000)])
    fetch(base + path,{signal,cache:"no-store"}).then(async response=>{
      if (response.status === 403) throw Error("Süper Lig 2026–2027 · Lisans kısıtlaması")
      if (response.status === 409) throw Error("Takım kimliği doğrulanamadı")
      if (!response.ok) throw Error("Yerel arşive erişilemedi")
      const data = await response.json()
      if (path.startsWith("/") ? data.id !== path.slice(1).split("?")[0] || data.teams?.length !== 2 :
          !Array.isArray(data.items) || !data.manifest) throw Error("Arşiv yanıtı doğrulanamadı")
      if (!controller.signal.aborted) set({key,data})
    }).catch(reason=>{
      if (!controller.signal.aborted) set({key,error:reason.name === "Error" ? reason.message : "Arşiv bağlantı hatası"})
    })
    return ()=>controller.abort()
  },[key,path])
  return {...(state?.key===key ? state : {}),retry:()=>retry(n=>n+1)}
}

export function ArchiveMatches({metadata=false}:{metadata?:boolean}) {
  const [league,choose] = useState("es.1")
  const [season,select] = useState("2026-2027")
  const [team,search] = useState("")
  const [day,date] = useState("")
  const [local,enable] = useState(false)
  useEffect(()=>enable(["localhost","127.0.0.1"].includes(location.hostname)),[])
  const {data,error,retry} = useArchive<Listing>("?"+new URLSearchParams({league,season,team,day}))
  if (!local) return null
  const part = data?.partitions.find(p=>p.league===league && p.season===season)
  return <Panel className="archive-ui mb-6 space-y-4 p-4 md:p-6">
    <h2 className="text-xl font-semibold">Tamamlanan maçlar · Bzzoiro</h2>
    <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
      <select aria-label="Arşiv ligi" value={league} onChange={e=>choose(e.target.value)}>
        {Object.entries(leagues).map(([id,name])=><option key={id} value={id}>{name}</option>)}
      </select>
      <select aria-label="Arşiv sezonu" value={season} onChange={e=>select(e.target.value)}>
        {["2026-2027","2025-2026","2024-2025"].map(s=><option key={s}>{s}</option>)}
      </select>
      {!metadata && <><input type="search" aria-label="Arşiv takımı" placeholder="Takım ara" value={team} onChange={e=>search(e.target.value)}/>
        <input type="date" aria-label="Arşiv günü" value={day} onChange={e=>date(e.target.value)}/></>}
    </div>
    {error ? <p role="alert">{error} <button onClick={retry}>Yeniden dene</button></p> : !data ?
      <div role="status" className="h-16 rounded-xl bg-muted motion-safe:animate-pulse">Arşiv okunuyor…</div> :
      <><p className="text-sm text-muted-foreground">Yerel Parquet · SHA-256 doğrulandı · {data.total} maç</p>
      {metadata && part ? <>
        {Object.entries({regulation:"Skor",corners:"Korner",first_half_corners:"İlk yarı korner",yellow_cards:"Sarı kart",red_cards:"Kırmızı kart"}).map(([key,label])=>
          <div key={key}>{label} · {part.counts[key]} kayıt · {part.counts.regulation-part.counts[key]} eksik
            <progress className="block w-full" max={part.counts.regulation} value={part.counts[key]}/></div>)}
        <p>Son gözlem · {formatMatchTime(part.updated)}</p>
        <details className="break-all"><summary>SHA-256</summary>Manifest {data.manifest}<br/>Parquet {part.sha256}</details>
      </> : <div className="grid max-h-96 gap-3 overflow-y-auto p-1 md:grid-cols-2 lg:grid-cols-3">
        {!data.total && <p>Maç bulunamadı</p>}
        {data.items.map(m=><Link key={m.id} href={"/mac-analisti?archive="+m.id}
          className="rounded-xl border bg-surface p-4 hover:border-primary">
          <small className="text-muted-foreground">{m.kickoff_utc ? formatMatchTime(m.kickoff_utc)+" TSİ" : m.date}</small>
          {[m.home_team,m.away_team].map((name,i)=><div className="mt-1 flex justify-between gap-2" key={name}>
            {name}<b>{m.regulation[i]}</b></div>)}
        </Link>)}
        {data.total>data.items.length && <p>Son 60 maç gösteriliyor. Daha eski maçlar için tarih seçin.</p>}
      </div>}</>}
  </Panel>
}

export function ArchiveAnalysis({id,day}:{id:string,day?:string}) {
  const router = useRouter()
  const {data,error,retry} = useArchive<Result>("/"+encodeURIComponent(id)+(day?"?day="+encodeURIComponent(day):""))
  const [size,setSize] = useState(5)
  const [venue,setVenue] = useState("all")
  return <AnalysisProgress pending={!data&&!error} complete={!!data} error={error} onRetry={retry}
    onCancel={()=>router.push("/mac-merkezi")}>
    {data && <div className="archive-ui space-y-5">
      <Link href="/mac-merkezi">← Maç Merkezi</Link>
      <h1 className="text-2xl font-semibold">{data.teams.map(t=>t.name).join(" – ")}</h1>
      <p className="text-sm text-muted-foreground">Bzzoiro · {data.day} öncesi sonuçlar · Güncel arşivle geriye dönük istatistik</p>
      <div className="flex flex-wrap gap-2">
        {[5,10,20].map(n=><button key={n} aria-pressed={n===size} onClick={()=>setSize(n)}>Son {n}</button>)}
        {Object.entries({all:"Genel",home:"İç saha",away:"Deplasman"}).map(([key,label])=>
          <button key={key} aria-pressed={venue===key} onClick={()=>setVenue(key)}>{label}</button>)}
      </div>
      <div className="grid gap-4 md:grid-cols-2">{data.teams.map(team=>{
        const {form,metrics}=team.samples[venue+"-"+size]
        return <Panel key={team.name} className="min-w-0 space-y-3 p-4">
          <h2 className="text-xl font-semibold">{team.name}</h2>
          <p>{form.matches} / {size} maç · {form.matches<5 ? "Yetersiz veri" : form.wins+" G · "+form.draws+" B · "+form.losses+" M"}</p>
          {Object.entries(metrics).map(([label,m])=>{
            const max = Math.max(1,...data.teams.map(t=>t.samples[venue+"-"+size].metrics[label].average??0))
            return <div key={label} data-metric={label}>
              <div className="flex flex-wrap justify-between gap-1 text-sm">
                <span>{label} <small>({m.sample_size} maç)</small></span>
                <strong>{m.average===null?"Yetersiz veri":m.average.toLocaleString("tr-TR")}</strong>
              </div>
              {m.average!==null && <progress aria-label={label} className="block w-full" value={m.average} max={label.endsWith("%")?100:max}/>}
              {m.total!==null && !label.endsWith("%") && <small>Toplam {m.total}</small>}
            </div>
          })}
        </Panel>
      })}</div>
      <p>İlk yarı skoru ve hakem adı için veri yok. Çubuklar maç başına ortalamayı veya belirtilen yüzdeyi gösterir.</p>
    </div>}
  </AnalysisProgress>
}
