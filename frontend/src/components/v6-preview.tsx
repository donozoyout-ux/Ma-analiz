"use client";
import { useEffect,useState } from "react";
import { MatchBanner,MatchDashboard } from "./advanced-match-dashboard";
import type { TeamProfile } from "./team-analysis-card";
type Fixture={id:string;date:string;competition:string;teams:[TeamProfile,TeamProfile]};
type Data={summary:{status:string;rows:number;slots:number;publishable:boolean;production:string;full_coverage:Record<string,number>};fixtures:Fixture[]};
export function V6Preview(){
 const [data,setData]=useState<Data>();const [selected,setSelected]=useState("");const [error,setError]=useState("");
 useEffect(()=>{const c=new AbortController();
  fetch("/api/v1/v6-preview",{cache:"no-store",signal:c.signal}).then(r=>{if(!r.ok)throw Error("Yerel arşiv okunamadı");return r.json();})
  .then((d:Data)=>{if(d.summary.status!=="ISOLATED_SOURCE_REPORTED_PREVIEW"||d.summary.publishable!==false||d.summary.production!=="NO_GO")throw Error("İzole kaynak gerekli");setData(d);setSelected(d.fixtures[0]?.id??"");})
  .catch(e=>{if(!c.signal.aborted)setError(String(e.message));});return()=>c.abort();},[]);
 const fixture=data?.fixtures.find(f=>f.id===selected);
 return <main style={{maxWidth:1200,margin:"auto",padding:16}}>
  <h1>V6.0 — Yerel analiz önizlemesi</h1>
  <p role="status">Kaynak bildirimli istatistikler; bağımsız doğrulama tamamlanmadı. Production NO-GO.</p>
  {error&&<p role="alert">{error}</p>}
  {!data&&!error&&<p>Yerel arşiv yükleniyor…</p>}
  {data&&<><p>{data.summary.rows.toLocaleString("tr-TR")} maç · {data.summary.slots} takım katılımı</p>
  <label>Maç seç <select aria-label="Maç seç" value={selected} onChange={e=>setSelected(e.target.value)}>{data.fixtures.map(f=><option key={f.id} value={f.id}>{f.date} · {f.teams.map(t=>t.team).join(" – ")}</option>)}</select></label></>}
  {fixture&&<><MatchBanner teams={[fixture.teams[0].team,fixture.teams[1].team]} context="Yerel kaynak bildirimi" kickoff={fixture.date}/><MatchDashboard key={fixture.id} teams={fixture.teams} sourceReported/></>}
 </main>;
}
