"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { dailyAnalysisHref, dailyQuery, type DailyMatch } from "@/lib/daily-analysis-link";
import { R2DailyBulletin } from "./r2-daily-bulletin";
import styles from "./r2-learning.module.css";
import advanced from "./advanced-match-analysis.module.css";

const reasons: Record<string, string> = {
  INSUFFICIENT_TEMPORAL_EVIDENCE: "Maç öncesi zaman kanıtı yetersiz.",
  INSUFFICIENT_DATA: "Bu sezonun doğrulanmış skorlu örneklemi yetersiz.",
  BLOCKED_SOURCE_LICENSE: "Bu lig ve sezon için kaynak lisansı engeli var.",
  WAITING_FOR_SOURCE: "Bu sezon için doğrulanmış kaynak bekleniyor.",
  VERIFIED_FIXTURE_NOT_FOUND: "Maç doğrulanmış arşivde bulunamadı.",
};
const markets: Record<string, string> = { "1X2": "Maç sonucu", OVER_UNDER_2_5: "2,5 gol", BTTS: "Karşılıklı gol" };
const selections: Record<string, string> = { OVER: "Üst", UNDER: "Alt", YES: "Var", NO: "Yok" };
const number = new Intl.NumberFormat("tr-TR", { maximumFractionDigits: 2 });
type Preview = {
  status: string; model_version: string; observation_cutoff: string;
  match: { home_team: string; away_team: string; date: string };
  sample_size: { league: number; home: number; away: number } | null;
  probabilities?: Record<string, Record<string, number>>;
  source_evidence: { latest_input_observation: string | null };
};

function useReport<T>(endpoint: string, query: string) {
  const [result, setResult] = useState<{ query: string; data?: T; error?: string }>();
  useEffect(() => {
    if (!query) return;
    const controller = new AbortController();
    fetch(`/api/v1/analysis/v3/${endpoint}?${query}`, { signal: controller.signal, cache: "no-store" })
      .then(async response => {
        const data = await response.json();
        if (!response.ok) throw new Error(reasons[data.detail] ?? "Doğrulanmış arşiv şu anda okunamadı.");
        if (!controller.signal.aborted) setResult({ query, data });
      })
      .catch(error => { if (!controller.signal.aborted) setResult({ query, error: error.message }); });
    return () => controller.abort();
  }, [endpoint, query]);
  return result?.query === query ? result : undefined;
}

export function DailyPredictions({ match }: { match?: DailyMatch }) {
  const preview = useReport<Preview>("probabilities", match ? dailyQuery(match).toString() : "");
  const report = preview?.data;
  return <section className={styles.root} aria-labelledby="prediction-v3-title">
    <header className={styles.hero}><h2 id="prediction-v3-title">Günlük deneysel tahminler</h2></header>
    <R2DailyBulletin />
    <div className={styles.comparison}>
      <article className={styles.card}>
        <h2>Analiz edilen maçlar</h2>
        {match ? <Link href={dailyAnalysisHref(match)} className="font-semibold text-red-700 underline">
          {report?.match.home_team ?? match.home} – {report?.match.away_team ?? match.away}</Link>
          : <p>Karşılaştırma için günlük maç listesinden bir maç seçin.</p>}
      </article>
      <article className={styles.card}>
        <h2>Model olasılıkları</h2>
        {!match ? <p>Maç seçildiğinde model kapsamı burada görünür.</p> : !preview ? <p role="status">Arşiv okunuyor…</p>
          : preview.error ? <p role="alert">{preview.error}</p> : report && <>
            <p>{report.model_version} · Kesim {report.observation_cutoff}</p>
            {report.source_evidence.latest_input_observation && <p>Son R2 gözlemi {report.source_evidence.latest_input_observation}</p>}
            {report.sample_size && <p>Lig n={report.sample_size.league} · İç saha n={report.sample_size.home} · Deplasman n={report.sample_size.away}</p>}
            {report.probabilities ? <>
              <p>Deneysel, kalibrasyonu doğrulanmamış model çıktısı. Yayın kaydı yok. Başlama saati bilinmiyor.</p>
              <dl className={advanced.facts}>{Object.entries(report.probabilities).map(([market, values]) =>
                <div key={market}><dt>{markets[market]}</dt><dd>{Object.entries(values).map(([key, value]) =>
                  `${selections[key] ?? key} %${number.format(value)}`).join(" · ")}</dd></div>)}</dl>
            </> : <p role="status">{reasons[report.status] ?? "Model çıktısı bulunamadı."}</p>}
          </>}
      </article>
    </div>
  </section>;
}
