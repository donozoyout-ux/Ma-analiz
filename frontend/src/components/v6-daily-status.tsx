"use client";

import { useEffect, useState } from "react";
import css from "./v6-preview.module.css";

type Score = { matches: number; accuracy: number; brier: number; log_loss: number };
type Report = {
  day?: string; finished_at?: string; active_matches?: number; pending_final_verification?: number;
  daily_predictions?: number; pending_predictions?: number; quota?: {
    r2_calls: number; r2_limit: number; throttled_sources: string[];
  };
  prediction_decisions?: Record<string, number>;
  performance?: Record<string,{ markets: Record<string,Score>; unscored_markets: number }>;
};
type Status = { status: string; last_archive?: string | null; reports: Record<string,Report>;
  jobs: { phase: string; state: string; started_at: string; error_code?: string }[] };
const time = (value?: string | null) => value ? new Date(value).toLocaleString("tr-TR",{timeZone:"Europe/Istanbul"}) : "—";
const phase: Record<string,string> = {collect:"Günlük toplama", tick:"Maç işleme", report:"Gece raporu"};
const states: Record<string,string> = {SUCCESS:"Başarılı", PARTIAL:"Kısmi", FAILED:"Başarısız",
  RUNNING:"Çalışıyor", SKIPPED:"Atlandı"};
const number = new Intl.NumberFormat("tr-TR", { maximumFractionDigits: 4 });

export function V6DailyStatus({ screen }: { screen: "system" | "performance" }) {
  const [data,setData] = useState<Status>();
  const [failed,setFailed] = useState(false);
  const [days,setDays] = useState("7");
  useEffect(() => {
    const controller = new AbortController();
    fetch("/api/v1/v6-daily-status",{signal:controller.signal,cache:"no-store"}).then(async response => {
      if (!response.ok) throw Error("OPERATIONS_UNAVAILABLE");
      return response.json() as Promise<Status>;
    }).then(setData).catch(() => { if (!controller.signal.aborted) setFailed(true); });
    return () => controller.abort();
  }, []);
  const heading = screen==="system"?"Günlük görevler":"Canlı tahmin performansı";
  if (failed || data?.status==="OPERATIONS_SQL_UNAVAILABLE") return <section className={css.panel}><h2>{heading}</h2><p role="status">Görev kayıtlarına ulaşılamıyor.</p></section>;
  if (!data) return <section className={css.panel}><h2>{heading}</h2><p role="status">Görev kayıtları okunuyor…</p></section>;
  if (data.status==="NO_RUNS_RECORDED") return <section className={css.panel}><h2>{heading}</h2><p>Üretim görev kaydı bulunamadı.</p></section>;
  const { tick, collect, report } = data.reports;
  if (screen==="performance") {
    const selection = report?.performance?.[days];
    return <section className={css.panel}><h2>{heading}</h2>
      <label>Dönem<select aria-label="Performans dönemi" value={days} onChange={e=>setDays(e.currentTarget.value)}>
        {[7,30,90].map(n=><option key={n} value={n}>Son {n} gün</option>)}
      </select></label>
      <p>Sonuç bekleyen tahmin kaydı · {report?.pending_predictions??"—"}</p>
      {selection&&<p>Ölçüm bekleyen pazar · {selection.unscored_markets}</p>}
      {selection&&Object.keys(selection.markets).length>0 ? <div className={css.scroll}><table>
        <caption>Model ve pazar bazında ölçümler</caption>
        <thead><tr><th>Pazar / model</th><th>Örneklem</th><th>Doğruluk</th><th>Brier</th><th>Log Loss</th></tr></thead>
        <tbody>{Object.entries(selection.markets).map(([key,value])=><tr key={key}>
          <th scope="row">{key}</th><td>{value.matches}</td><td>%{number.format(100*value.accuracy)}</td>
          <td>{number.format(value.brier)}</td><td>{number.format(value.log_loss)}</td>
        </tr>)}</tbody></table></div> : <p>{selection?"Bu dönemde ölçülmüş tahmin bulunamadı.":"Doğrulanmış performans raporuna ulaşılamıyor."}</p>}
    </section>;
  }
  const quota=tick?.quota??collect?.quota;
  const today=new Date().toLocaleDateString("sv-SE",{timeZone:"Europe/Istanbul"});
  const counts=[tick,collect,report].find(candidate=>candidate?.day===today);
  return <section className={css.panel}><h2>{heading}</h2>
    {data.status==="OPERATIONS_REPORT_UNAVAILABLE"&&<p role="status">Bazı görev raporları okunamadı.</p>}
    <dl>
      <dt>Son günlük toplama</dt><dd>{time(collect?.finished_at)}</dd>
      <dt>Son doğrulanmış arşivleme</dt><dd>{time(data.last_archive)}</dd>
      <dt>Son görevdeki aktif maçlar</dt><dd>{tick?.active_matches??collect?.active_matches??"—"}</dd>
      <dt>Bekleyen final doğrulamaları</dt><dd>{tick?.pending_final_verification??"—"}</dd>
      <dt>Günlük doğrulanmış tahmin</dt><dd>{counts?.daily_predictions??"—"}</dd>
      <dt>Son görevdeki R2 istekleri</dt><dd>{quota?quota.r2_calls+" / "+quota.r2_limit:"—"}</dd>
      <dt>Kaynak kota durumu</dt><dd>{quota?quota.throttled_sources.join(", ")||"Kota engeli gözlenmedi":"—"}</dd>
    </dl>
    <div className={css.scroll}><table><caption>Son görevler</caption>
      <thead><tr><th>Görev</th><th>Başlangıç</th><th>Durum</th></tr></thead>
      <tbody>{data.jobs.map((job,i)=><tr key={i}><th scope="row">{phase[job.phase]??job.phase}</th>
        <td>{time(job.started_at)}</td><td>{states[job.state]??job.state}{job.error_code&&" · "+job.error_code}</td>
      </tr>)}</tbody>
    </table></div>
  </section>;
}
