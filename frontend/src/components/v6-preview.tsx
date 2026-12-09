"use client";
import { useEffect,useState } from "react";
import { MatchBanner,MatchDashboard } from "./advanced-match-dashboard";
import css from "./v6-preview.module.css";
import type { TeamProfile } from "./team-analysis-card";
type Rating={elo:number;power:number;matches:number};
type RatedTeam=TeamProfile & {rating?:Rating|null};
type Bot={model:string;sections:Record<string,{evidence_id:string;text:string}[]>};
type Fixture={id:string;date:string;competition:string;teams:[RatedTeam,RatedTeam];bot:Record<string,Bot>;poisson?:{home_goals:number;away_goals:number;probabilities:number[];over_2_5:number;btts:number}|null};
type Market={matches:number;log_loss:number;brier:number;accuracy:number};
type Data={summary:{calibration:{status:string;factor:number;holdout_start?:string;markets:Record<string,Market>;baseline:Record<string,Market>};cross_league:{status:string;pairs:{leagues:string[];matches:number;first_league_result_share:number|null}[]};status:string;rows:number;slots:number;publishable:boolean;production:string;full_coverage:Record<string,number>;ranking:Record<string,{team:string;elo:number;matches:number}[]>;backtest:Record<string,{mode:string;evaluated:number;trained:number;log_loss:number|null;brier:number|null}>};fixtures:Fixture[]};
export function V6Preview(){
 const [data,setData]=useState<Data>();const [selected,setSelected]=useState("");const [error,setError]=useState("");
 useEffect(()=>{const c=new AbortController();
  fetch("/api/v1/v6-preview",{cache:"no-store",signal:c.signal}).then(r=>{if(!r.ok)throw Error("Yerel arşiv okunamadı");return r.json();})
  .then((d:Data)=>{if(d.summary.status!=="ISOLATED_SOURCE_REPORTED_PREVIEW"||d.summary.publishable!==false||d.summary.production!=="NO_GO")throw Error("İzole kaynak gerekli");setData(d);setSelected(d.fixtures[0]?.id??"");})
  .catch(e=>{if(!c.signal.aborted)setError(String(e.message));});return()=>c.abort();},[]);
 const [size,setSize]=useState<5|10|20>(5);
 const [rankLeague,setRankLeague]=useState("de.bl1");
 const fixture=data?.fixtures.find(f=>f.id===selected);
 return <main className={css.page}>
  <h1>V6.0 — Yerel analiz önizlemesi</h1>
  <p role="status">Kaynak bildirimli istatistikler; bağımsız doğrulama tamamlanmadı. Production NO-GO.</p>
  {error&&<p role="alert">{error}</p>}
  {!data&&!error&&<p>Yerel arşiv yükleniyor…</p>}
  {data&&<><p>{data.summary.rows.toLocaleString("tr-TR")} maç · {data.summary.slots} takım katılımı</p>
  <label>Maç seç <select aria-label="Maç seç" value={selected} onChange={e=>setSelected(e.target.value)}>{data.fixtures.map(f=><option key={f.id} value={f.id}>{f.date} · {f.teams.map(t=>t.team).join(" – ")}</option>)}</select></label></>}
  {fixture&&<><MatchBanner teams={[fixture.teams[0].team,fixture.teams[1].team]} context="Yerel kaynak bildirimi" kickoff={fixture.date}/><section className={css.panel}><h2>Yerel Elo (lig içi)</h2>{fixture.teams.map(t=><p key={t.team}>{t.team}: {t.rating ? `${t.rating.elo} Elo · ${t.rating.matches} maç` : "Yetersiz kimlik/veri"}</p>)}<p>Farklı liglerin puanları doğrudan karşılaştırılamaz.</p>{fixture.poisson&&<><h3>Poisson — deneysel gol modeli</h3><p>Beklenen gol: {fixture.poisson.home_goals} – {fixture.poisson.away_goals}</p><p>1 / X / 2: {fixture.poisson.probabilities.map(p=>(p*100).toFixed(1)+"%").join(" / ")}</p></>}</section><MatchDashboard key={fixture.id} teams={fixture.teams} sourceReported selectedSize={size} onSizeChange={setSize} commentary={fixture.bot?.[String(size)]} scores={fixture.teams.every(t=>t.rating)&&fixture.poisson?[fixture.teams[0].rating!.power,fixture.teams[1].rating!.power]:undefined} advantage="Lig içi Elo dönüşümü; kazanma olasılığı değildir"/></>}
 {data&&<section className={css.panel}><h2>Lig içi Elo sıralaması</h2><select aria-label="Elo ligi" value={rankLeague} onChange={e=>setRankLeague(e.target.value)}>{Object.keys(data.summary.ranking).map(l=><option key={l}>{l}</option>)}</select><ol className={css.ranking}>{data.summary.ranking[rankLeague]?.slice(0,30).map((t,i)=><li key={i}><span className={css.rank}>{i+1}</span><div><strong>{t.team}</strong><small>{t.matches} maç</small><meter min={1000} max={2200} value={Math.max(1000,Math.min(2200,t.elo))}/></div><b>{t.elo.toLocaleString("tr-TR")}</b></li>)}</ol><h2>Geçmiş testleri</h2>{Object.values(data.summary.backtest).map(b=><p key={b.mode}>{b.mode}: {b.evaluated} test maçı; Log loss {b.log_loss?.toFixed(3)??"—"}; Brier {b.brier?.toFixed(3)??"—"}</p>)}<h2>Kronolojik kalibrasyon</h2><p>Test başlangıcı: {data.summary.calibration.holdout_start??"—"} · Gol katsayısı: {data.summary.calibration.factor} · Deneysel</p><div className={css.scroll}><table><thead><tr><th>Pazar</th><th>Maç</th><th>Log loss</th><th>Brier</th><th>Doğruluk</th></tr></thead><tbody>{Object.entries(data.summary.calibration.markets).map(([key,m])=><tr key={key}><td>{key}</td><td>{m.matches}</td><td>{m.log_loss.toFixed(3)}</td><td>{m.brier.toFixed(3)}</td><td>{(m.accuracy*100).toFixed(1)}%</td></tr>)}</tbody></table></div><h2>Ligler arası kanıt</h2><p>{data.summary.cross_league.status==="INSUFFICIENT_CROSS_LEAGUE_EVIDENCE"?"Yeterli ortak kimlikli kupa maçı yok. Global Elo üretilmedi.":"Lig çiftlerine ait deneysel kupa sonuçları; global Elo değildir."}</p>{data.summary.cross_league.pairs.map(p=><p key={p.leagues.join("/")}>{p.leagues.join(" / ")} · {p.matches} maç</p>)}</section>}
 </main>;
}
