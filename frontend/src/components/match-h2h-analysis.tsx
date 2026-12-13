"use client";
import { useCallback, useEffect, useState } from "react";
import { type Match } from "@/lib/matches";
import { formatMatchTime } from "@/lib/matches";
import { ArrowLeftRight, Trophy, Minus, ShieldX, CalendarDays, Flag, Info, RefreshCw, Filter, TrendingUp, Circle, Square } from "lucide-react";
import { Panel } from "@/components/ds/panel";

export type H2HWindow = {
  played: number;
  team_a_wins: number;
  draws: number;
  team_b_wins: number;
  team_a: string;
  team_b: string;
  goals_for: number;
  goals_against: number;
  avg_goals_for: number | null;
  avg_goals_against: number | null;
  over_15: number; over_35: number; referee_samples: number;
  over_25: number;
  under_25: number;
  btts: number;
  corners: { total: number | null; samples: number; avg: number | null };
  first_half_corners: { total: number | null; samples: number; avg: number | null };
  yellow_cards: { total: number | null; samples: number; avg: number | null };
  red_cards: { total: number | null; samples: number; avg: number | null };
  referees: string[];
};

export type H2HMatchRow = {
  kickoff_utc: string | null;
  date: string | null;
  home_team: string;
  away_team: string;
  home_score: number | null;
  away_score: number | null;
  status: string;
  competition: string | null;
  season: string | null;
  league: string | null;
  venue: string;
  corners: { home: number | null; away: number | null } | null;
  referee: string | null;
};

export type H2HResult = {
  team_a: { name: string; id: number | null };
  team_b: { name: string; id: number | null };
  as_of: string;
  total_h2h: number;
  windows: { all: H2HWindow; "5": H2HWindow; "10": H2HWindow; "20": H2HWindow };
  matches: H2HMatchRow[];
  note: string;
};

type FilterState = {
  window: "5" | "10" | "20" | "all";
  venue: "all" | "home" | "away";
  competition: string;
  season: string;
  date_from: string;
  date_to: string;
};


const COMPETITIONS: Record<string,string> = {
  "en.pl":"Premier League", "es.1":"La Liga", "de.bl1":"Bundesliga", "it.1":"Serie A",
  "fr.1":"Ligue 1", "be.1":"Pro League", "tr.1":"Süper Lig",
  "uefa.cl":"Şampiyonlar Ligi", "uefa.el":"Avrupa Ligi", "uefa.ecl":"Konferans Ligi",
};
const initialFilters: FilterState = { window:"all", venue:"all", competition:"", season:"", date_from:"", date_to:"" };
const number = (v: number) => v.toLocaleString("tr-TR", { maximumFractionDigits: 2 });
const percent = (v: number, n: number) => n > 0 ? "%" + number(Math.round(v / n * 1000) / 10) : "—";
const value = (v: number | null | undefined, n: number) => n > 0 && typeof v === "number" && Number.isFinite(v) ? number(v) : "—";

function Stat({label, amount, samples, icon: Icon = Circle, tone = ""}: {
  label:string; amount:string; samples:number; icon?:typeof Circle; tone?:string
}) {
  return <div className="flex min-w-0 items-center gap-2 rounded-lg border bg-surface/50 px-2.5 py-2">
    <Icon aria-hidden="true" className={"size-3.5 shrink-0 " + (tone || "text-muted-foreground")} />
    <div className="min-w-0 flex-1">
      <div className="text-[11px] leading-tight text-muted-foreground">{label}</div>
      <div className="mt-0.5 flex flex-wrap items-baseline gap-x-1.5">
        <strong className="tabular text-sm font-semibold text-foreground">{amount}</strong>
        <span className="text-[10px] text-muted-foreground">{samples} maç</span>
      </div>
    </div>
  </div>;
}

export function MatchH2HAnalysis({ match }: { match: Match }) {
  // Keying the inner panel also resets filters when a different fixture is selected.
  return <H2HPanel key={match.id} match={match} />;
}

function H2HPanel({ match }: { match: Match }) {
  const [filters, setFilters] = useState<FilterState>(initialFilters);
  const [result, setResult] = useState<{ key:string; data:H2HResult } | null>(null);
  const [failure, setFailure] = useState<{ key:string; message:string } | null>(null);
  const [catalog, setCatalog] = useState<{ seasons:string[]; competitions:string[] }>({seasons:[],competitions:[]});
  const [retry, setRetry] = useState(0);
  const leagueKey = (match as Match & { league_id?: string | null }).league_id || Object.keys(COMPETITIONS).find(k=>COMPETITIONS[k]===match.league_name) || match.league_name || "";
  const params = new URLSearchParams({home_team:match.home_team, away_team:match.away_team,
    league:leagueKey, as_of:match.start_time, match_id:match.id});
  if(filters.window!=="all") params.set("window",filters.window);
  if(filters.venue!=="all") params.set("venue",filters.venue);
  if(filters.competition) params.set("competition",filters.competition);
  if(filters.season) params.set("season",filters.season);
  if(filters.date_from) params.set("date_from",filters.date_from);
  if(filters.date_to) params.set("date_to",filters.date_to);
  const query = params.toString();
  const requestKey = query + "#" + retry;
  const fetchH2H = useCallback(async (signal:AbortSignal) => {
    if(!match.home_team || !match.away_team || !leagueKey || !match.start_time) throw new Error("Maç bilgisi yetersiz");
    const res = await fetch("/api/v1/h2h?" + query,{cache:"no-store",signal});
    if(!res.ok) throw new Error("Karşılıklı geçmiş yüklenemedi");
    const json:H2HResult = await res.json();
    if(!json?.windows?.[filters.window] || !Array.isArray(json.matches) || !json.team_a || !json.team_b)
      throw new Error("Geçmiş yanıtı doğrulanamadı");
    if(signal.aborted) return;
    setCatalog(prev=>({
      seasons:Array.from(new Set([...prev.seasons,...json.matches.map(m=>m.season).filter((s):s is string=>!!s)])).sort().reverse(),
      competitions:Array.from(new Set([...prev.competitions,...json.matches.map(m=>m.competition).filter((s):s is string=>!!s)])).sort(),
    }));
    setResult({key:requestKey,data:json});
  },[query,requestKey,match.home_team,match.away_team,match.start_time,leagueKey,filters.window]);

  useEffect(()=>{
    const controller=new AbortController();
    fetchH2H(controller.signal).catch(e=>{
      if(!controller.signal.aborted) setFailure({key:requestKey,message:e instanceof Error?e.message:"H2H yüklenemedi"});
    });
    return ()=>controller.abort();
  },[fetchH2H,requestKey]);

  const data = result?.key===requestKey ? result.data : null;
  const error = failure?.key===requestKey ? failure.message : null;
  const w = data?.windows[filters.window];
  const n = w?.played ?? 0;
  const selectedLabel = filters.window==="all"?"Tümü":"Son "+filters.window;
  const controlClass = "min-w-0 w-full rounded-lg border bg-surface px-2 py-2 text-xs text-foreground focus-visible:outline-2 focus-visible:outline-primary";
  const outcome = w ? [
    {label:"Galibiyet",count:w.team_a_wins,icon:Trophy,style:"border-primary/40 bg-primary/10 text-primary"},
    {label:"Beraberlik",count:w.draws,icon:Minus,style:"border-border bg-surface text-foreground"},
    {label:"Mağlubiyet",count:w.team_b_wins,icon:ShieldX,style:"border-destructive/40 bg-destructive/10 text-destructive"}
  ] : [];
  return (
    <Panel aria-label="Karşılıklı Geçmiş (H2H)" data-h2h-panel="" className="overflow-hidden">
      <header className="flex items-start gap-2.5 border-b p-3.5">
        <div className="grid size-9 shrink-0 place-items-center rounded-lg border border-primary/30 bg-primary/10 text-primary">
          <ArrowLeftRight aria-hidden="true" className="size-5"/>
        </div>
        <div className="min-w-0 flex-1">
          <h2 className="text-sm font-semibold leading-tight">Karşılıklı Geçmiş (H2H)</h2>
          <p className="mt-1 break-words text-xs text-muted-foreground">{match.home_team} · {match.away_team}</p>
        </div>
        {data && <span className="shrink-0 rounded-full border border-primary/25 bg-primary/10 px-2 py-1 text-[10px] font-medium text-primary">{data.total_h2h} maç</span>}
      </header>
      <div className="space-y-3 p-3.5">
        <div className="flex items-start gap-2 rounded-lg border bg-surface/60 p-2.5 text-xs leading-relaxed text-muted-foreground">
          <Info aria-hidden="true" className="mt-0.5 size-4 shrink-0 text-primary"/>
          <p>Sonuçlar {match.home_team} baz alınarak gösterilir. Yalnızca bu maçtan önceki doğrulanmış karşılaşmalar kullanılır.</p>
        </div>
        <div className="space-y-2">
          <div className="flex items-center gap-1.5 text-xs font-semibold"><Filter aria-hidden="true" className="size-3.5 text-primary"/>Karşılaşma filtreleri</div>
          <div className="grid grid-cols-2 gap-2">
            <label className="min-w-0 space-y-1 text-[11px] text-muted-foreground">Zaman aralığı
              <select aria-label="H2H zaman aralığı" value={filters.window} className={controlClass} onChange={e=>setFilters(f=>({...f,window:e.target.value as FilterState["window"]}))}>
                <option value="5">Son 5</option><option value="10">Son 10</option><option value="20">Son 20</option><option value="all">Tümü</option>
              </select>
            </label>
            <label className="min-w-0 space-y-1 text-[11px] text-muted-foreground">Saha
              <select aria-label="H2H saha" value={filters.venue} className={controlClass} onChange={e=>setFilters(f=>({...f,venue:e.target.value as FilterState["venue"]}))}>
                <option value="all">Hepsi</option><option value="home">İç saha</option><option value="away">Deplasman</option>
              </select>
            </label>
            <label className="min-w-0 space-y-1 text-[11px] text-muted-foreground">Sezon
              <select aria-label="H2H sezon" value={filters.season} className={controlClass} onChange={e=>setFilters(f=>({...f,season:e.target.value}))}>
                <option value="">Hepsi</option>{catalog.seasons.map(s=><option key={s} value={s}>{s}</option>)}
              </select>
            </label>
            <label className="min-w-0 space-y-1 text-[11px] text-muted-foreground">Turnuva
              <select aria-label="H2H turnuva" value={filters.competition} className={controlClass} onChange={e=>setFilters(f=>({...f,competition:e.target.value}))}>
                <option value="">Hepsi</option>{catalog.competitions.map(c=><option key={c} value={c}>{COMPETITIONS[c]||c}</option>)}
              </select>
            </label>
          </div>
        </div>
        {error ? <div role="alert" className="rounded-lg border border-destructive/30 bg-destructive/5 p-3 text-xs">
          <p>{error}</p><button type="button" className="mt-2 inline-flex items-center gap-1 rounded-md border px-2 py-1.5 text-primary" onClick={()=>setRetry(i=>i+1)}><RefreshCw className="size-3.5"/>Tekrar dene</button>
        </div> : !w || !data ? <div role="status" className="flex items-center gap-2 rounded-lg border p-4 text-xs text-muted-foreground"><RefreshCw className="size-4 motion-safe:animate-spin text-primary"/>Karşılıklı geçmiş yükleniyor…</div> : <>
          <div className="flex items-center justify-between gap-2 text-[11px] text-muted-foreground">
            <span>{selectedLabel} · {n} karşılaşma</span>{n>0&&n<5&&<span className="text-warning">Sınırlı örneklem</span>}
          </div>
          <div className="grid grid-cols-3 gap-1.5">
            {outcome.map(({label,count,icon:Icon,style})=><div key={label} className={"min-w-0 rounded-lg border p-2 "+style}>
              <Icon aria-hidden="true" className="mb-1 size-4"/>
              <div className="break-words text-[10px] font-medium">{label}</div>
              <div className="mt-1 flex flex-wrap items-baseline gap-x-1.5"><strong className="tabular text-lg leading-none">{n?count:"—"}</strong><span className="text-[10px]">{percent(count,n)}</span></div>
            </div>)}
          </div>
          {n>0 && <div className="flex h-1.5 overflow-hidden rounded-full bg-muted" aria-hidden="true">
            {outcome.map((o,i)=><span key={o.label} className={["bg-primary","bg-muted-foreground/60","bg-destructive"][i]} style={{width:(o.count/n*100)+"%"}}/>)}
          </div>}
          <div className="grid grid-cols-2 gap-1.5">
            <Stat label="Ortalama toplam gol" amount={value(n?(w.goals_for+w.goals_against)/n:null,n)} samples={n}/>
            <Stat label="2,5 üst" amount={percent(w.over_25,n)} samples={n} icon={TrendingUp} tone="text-primary"/>
            <Stat label="Karşılıklı gol" amount={percent(w.btts,n)} samples={n}/>
            <Stat label="2,5 alt" amount={percent(w.under_25,n)} samples={n}/>
            <Stat label="Korner ort." amount={value(w.corners.avg,w.corners.samples)} samples={w.corners.samples} icon={Flag} tone="text-primary"/>
            <Stat label="İlk yarı korner" amount={value(w.first_half_corners.avg,w.first_half_corners.samples)} samples={w.first_half_corners.samples} icon={Flag}/>
            <Stat label="Sarı kart ort." amount={value(w.yellow_cards.avg,w.yellow_cards.samples)} samples={w.yellow_cards.samples} icon={Square} tone="text-warning"/>
            <Stat label="Kırmızı kart ort." amount={value(w.red_cards.avg,w.red_cards.samples)} samples={w.red_cards.samples} icon={Square} tone="text-destructive"/>
          </div>
          <details className="rounded-lg border bg-surface/30">
            <summary className="cursor-pointer px-3 py-2 text-xs font-medium text-primary">Ayrıntılı gol ve hakem istatistikleri</summary>
            <div className="grid grid-cols-2 gap-1.5 border-t p-2">
              <Stat label="Atılan gol" amount={value(w.goals_for,n)} samples={n}/>
              <Stat label="Yenilen gol" amount={value(w.goals_against,n)} samples={n}/>
              <Stat label="Ort. atılan" amount={value(w.avg_goals_for,n)} samples={n}/>
              <Stat label="Ort. yenilen" amount={value(w.avg_goals_against,n)} samples={n}/>
              <Stat label="1,5 alt / üst" amount={n?(n-w.over_15)+" / "+w.over_15:"—"} samples={n}/>
              <Stat label="3,5 alt / üst" amount={n?(n-w.over_35)+" / "+w.over_35:"—"} samples={n}/>
              <div className="col-span-2 rounded-lg border p-2 text-xs"><span className="text-muted-foreground">Hakem · {w.referee_samples} maç</span><p className="mt-1 break-words">{w.referee_samples?w.referees.join(", ")||"—":"—"}</p></div>
            </div>
          </details>
          <div className="border-t pt-3">
            <h3 className="mb-2 flex items-center gap-1.5 text-xs font-semibold"><CalendarDays aria-hidden="true" className="size-4 text-primary"/>Geçmiş karşılaşmalar ({data.matches.length})</h3>
            <div className="space-y-1.5">
              {data.matches.map((m,i)=><article key={(m.kickoff_utc||m.date||"")+":"+i} className="rounded-lg border bg-surface/40 p-2.5">
                <div className="flex flex-wrap items-center justify-between gap-1 text-[10px] text-muted-foreground">
                  <span>{formatMatchTime(m.kickoff_utc)}</span>
                  <span>{COMPETITIONS[m.competition||""]||m.competition||"—"}{m.season?" · "+m.season:""}</span>
                </div>
                <div className="my-2 grid grid-cols-[minmax(0,1fr)_auto_minmax(0,1fr)] items-center gap-2">
                  <span className="break-words text-right text-xs font-medium">{m.home_team}</span>
                  <strong className="tabular whitespace-nowrap rounded-md border border-primary/25 bg-primary/10 px-2 py-1 text-sm text-primary">{m.home_score??"—"} – {m.away_score??"—"}</strong>
                  <span className="break-words text-xs font-medium">{m.away_team}</span>
                </div>
                <div className="flex flex-wrap items-center justify-between gap-1 border-t pt-1.5 text-[10px] text-muted-foreground">
                  <span>{m.venue==="home"?"İç saha":m.venue==="away"?"Deplasman":"Nötr / bilinmiyor"}</span>
                  <span className="break-words">Hakem: {m.referee||"—"}</span>
                </div>
              </article>)}
              {!data.matches.length && <p className="rounded-lg border border-dashed p-3 text-xs text-muted-foreground">Filtreye uyan geçmiş karşılaşma bulunamadı.</p>}
            </div>
          </div>
          {data.note && <p className="break-words text-[10px] leading-relaxed text-muted-foreground">{data.note}</p>}
        </>}
      </div>
    </Panel>
  );
}
