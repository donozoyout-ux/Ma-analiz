"use client";

import { useEffect, useState } from "react";
import { archiveLeagues, archiveSeasons } from "@/lib/archive-scope";
import styles from "./r2-learning.module.css";

const outcomes: Record<string, string> = {PENDING:"Sonuç bekleniyor", FINAL:"Doğrulanmış sonuç", CANCELLED:"İptal",
  POSTPONED:"Ertelendi", RETRACTED:"Sonuç geri çekildi", DISPUTED:"Kaynak çelişkisi", RESULT_UNVERIFIED:"Sonuç doğrulanamadı"};
const marketNames: Record<string, string> = {"1X2":"1/X/2", OVER_UNDER_2_5:"2,5 üst / alt", BTTS:"Karşılıklı gol"};
const dimensions: Record<string, string> = {overall:"Tüm kapsam", league:"Lig", season:"Sezon", model:"Model"};
const leagueNames = ["Bundesliga", "Premier League", "La Liga", "Ligue 1", "Serie A", "Belçika Pro League", "Süper Lig"];
const percent = new Intl.NumberFormat("tr-TR", {style:"percent", maximumFractionDigits:1});
const decimal = new Intl.NumberFormat("tr-TR", {maximumFractionDigits:4});
const datetime = new Intl.DateTimeFormat("tr-TR", {dateStyle:"medium", timeStyle:"short", timeZone:"Europe/Istanbul"});

type Item = { id:string; home_team:string; away_team:string; kickoff_at:string; published_at:string; model_version:string;
  league:string; season:string; status:string; actual_score:[number,number]|null; publication_version:number;
  probabilities:Record<string,Record<string,number>> };
type Bucket = {selection:string; range:[number,number]; n:number; mean_probability:number; observed_rate:number};
type Market = {accuracy:number; brier:number; log_loss:number; won:number; lost:number; calibration:Bucket[]};
type Group = {dimension:string; scope:string; evaluated:number; verified_publications:number; markets:Record<string,Market>|null};
type Page = {status:string; items:Item[]; next_offset:number|null};
type Performance = {status:string; groups:Group[]};

function useLedgerData<T>(path:string) {
  const [result,setResult] = useState<{path:string; data?:T; error?:string}>();
  useEffect(() => {
    const controller = new AbortController();
    fetch(`/api/v1/analysis/v4/${path}`, {cache:"no-store", signal:controller.signal})
      .then(async response => {
        if (!response.ok) throw new Error(response.status === 422 ? "Performans için lig ve sezon kapsamını daraltın."
          : "Doğrulanmış tahmin kayıtları şu anda okunamadı.");
        const data = await response.json() as T;
        if (!controller.signal.aborted) setResult({path,data});
      })
      .catch(error => {if (!controller.signal.aborted) setResult({path,error:error.message});});
    return () => controller.abort();
  },[path]);
  return result?.path===path ? result : undefined;
}

function Calibration({market}: {market:Market}) {
  return <ul className={styles.coverage}>{market.calibration.map(bucket => <li key={bucket.selection+bucket.range[0]}>
    <strong>{bucket.selection} · {percent.format(bucket.range[0])}–{percent.format(bucket.range[1])} · n={bucket.n}</strong>
    <div className="grid gap-1 text-sm">
      <label>Ortalama olasılık {percent.format(bucket.mean_probability)} <meter min={0} max={1} value={bucket.mean_probability}/></label>
      <label>Gerçekleşme {percent.format(bucket.observed_rate)} <meter min={0} max={1} value={bucket.observed_rate}/></label>
    </div>
  </li>)}</ul>;
}

export function PredictionLedger() {
  const [tab,setTab] = useState("all");
  const [offset,setOffset] = useState(0);
  const [league,setLeague] = useState("");
  const [season,setSeason] = useState("");
  const scope = new URLSearchParams();
  if (league) scope.set("league",league);
  if (season) scope.set("season",season);
  const listed = useLedgerData<Page>(`ledger?offset=${offset}&${scope}`);
  const evaluated = useLedgerData<Performance>(`performance?${scope}`);
  const page = listed?.data;
  const report = evaluated?.data;
  const items = (page?.items ?? []).filter(item => tab === "all" || (tab === "final" ? item.status === "FINAL"
    : item.status === "PENDING" || item.status === "RESULT_UNVERIFIED"));
  return <section className={styles.root} aria-labelledby="ledger-v4-title">
    <header className={styles.hero}><h2 id="ledger-v4-title">Tahmin kayıt defteri</h2>
      <p>Bağımsız maç öncesi yayın ve normal süre sonuç kanıtları</p></header>
    <div className={styles.controls}>
      <label>Defter ligi<select value={league} onChange={event => {setLeague(event.target.value); setOffset(0);}}>
        <option value="">Tüm ligler</option>{archiveLeagues.map((value,index) => <option key={value} value={value}>{leagueNames[index]}</option>)}
      </select></label>
      <label>Defter sezonu<select value={season} onChange={event => {setSeason(event.target.value); setOffset(0);}}>
        <option value="">Tüm sezonlar</option>{archiveSeasons.map(value => <option key={value}>{value}</option>)}
      </select></label>
    </div>
    <nav className="flex flex-wrap gap-2" aria-label="Tahmin kayıtları">
      {[["all","Yayınlanmış tahminler"],["pending","Bekleyen sonuçlar"],["final","Doğrulanmış sonuçlar"]].map(([key,label]) =>
        <button type="button" key={key} aria-pressed={tab===key} onClick={() => setTab(key)}>{label}</button>)}
    </nav>
    {listed?.error ? <p role="alert">{listed.error}</p> : !page ? <p role="status">Yayın kayıtları okunuyor…</p> :
      !items.length ? <p role="status">{page.status === "NOT_CONFIGURED"
        ? "V4 salt okunur defteri henüz yapılandırılmadı."
        : "Bu sayfa ve filtre için doğrulanmış kayıt bulunmuyor."}</p> :
      <div className={styles.comparison}>{items.map(item => <article key={item.id} className={styles.card}>
        <h3>{item.home_team} – {item.away_team}</h3>
        <p>{item.league} · {item.season} · {item.model_version} · Sürüm {item.publication_version}</p>
        <p>Yayın {datetime.format(new Date(item.published_at))} · Başlama {datetime.format(new Date(item.kickoff_at))}</p>
        <p>{outcomes[item.status] ?? item.status}{item.actual_score && ` · ${item.actual_score.join("–")}`}</p>
        <details>
          <summary>Yayınlanan olasılıklar</summary>
          {Object.entries(item.probabilities).map(([market, values]) => <p key={market}><strong>{marketNames[market]}</strong>
            {" · "}{Object.entries(values).map(([label, value]) => `${label} ${percent.format(value)}`).join(" · ")}</p>)}
        </details>
        <a className="font-semibold text-red-700 underline" href={`/api/v1/analysis/v4/ledger/${item.id}`}>Yayın ve sonuç kanıtı</a>
      </article>)}</div>}
    {page && (offset > 0 || page.next_offset !== null) && <div className="flex gap-2">
      <button type="button" disabled={!offset} onClick={() => setOffset(Math.max(0,offset-30))}>Önceki</button>
      <button type="button" disabled={page.next_offset===null} onClick={() => setOffset(page.next_offset ?? offset)}>Sonraki</button>
    </div>}
    <section className={styles.card}>
      <h2>Model performansı ve kalibrasyon</h2>
      {evaluated?.error ? <p role="alert">{evaluated.error}</p> : !report ? <p role="status">Performans okunuyor…</p> :
        report.status === "NOT_EVALUABLE" ? <p role="status">Yayın ve sonuç kanıtı birlikte doğrulanmış tahmin bulunmadığından performans hesaplanamıyor.</p> :
        <div className={styles.stack}>{report.groups.map(group => <details key={group.dimension+group.scope} open={group.dimension==="overall"}>
          <summary>{dimensions[group.dimension]} {group.scope==="all" ? "" : group.scope} · {group.evaluated}/{group.verified_publications} değerlendirildi</summary>
          {group.markets && Object.entries(group.markets).map(([key,market]) => <article key={key} className={styles.card}>
            <h3>{marketNames[key]}</h3>
            <p>Doğru {market.won} · Yanlış {market.lost} · İsabet {percent.format(market.accuracy)}</p>
            <p>Brier {decimal.format(market.brier)} · Log Loss {decimal.format(market.log_loss)}</p>
            <Calibration market={market}/>
          </article>)}
        </details>)}</div>}
    </section>
  </section>;
}
