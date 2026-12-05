"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { archiveLeagues, archiveSeasons } from "@/lib/archive-scope";
import { dailyAnalysisHref, dailyQuery, type DailyMatch } from "@/lib/daily-analysis-link";
import { R2DailyBulletin } from "./r2-daily-bulletin";
import styles from "./r2-learning.module.css";
import advanced from "./advanced-match-analysis.module.css";

const reasons: Record<string, string> = {
  INSUFFICIENT_TEMPORAL_EVIDENCE: "Maç öncesi zaman kanıtı yetersiz.",
  INSUFFICIENT_DATA: "Bu sezonun doğrulanmış skorlu örneklemi yetersiz.",
  MODEL_NOT_CALIBRATED: "Zaman ayrımlı kalibrasyon eşiklerini geçen pazar bulunamadı.",
  BLOCKED_SOURCE_LICENSE: "Bu lig ve sezon için kaynak lisansı engeli var.",
  WAITING_FOR_SOURCE: "Bu sezon için doğrulanmış kaynak bekleniyor.",
  VERIFIED_FIXTURE_NOT_FOUND: "Maç doğrulanmış arşivde bulunamadı.",
};
const leagueNames = ["Bundesliga", "Premier League", "La Liga", "Ligue 1", "Serie A", "Belçika Pro League", "Süper Lig"];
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
type Evaluation = { status: string; sample_size: number; evaluated: number; model_version: string;
  excluded: Record<string, number> };

function useReport<T>(endpoint: string, query: string) {
  const [result, setResult] = useState<{ query: string; data?: T; error?: string }>();
  useEffect(() => {
    if (!query) return;
    const controller = new AbortController();
    const timeout = AbortSignal.timeout(15000);
    fetch(`/api/v1/analysis/v3/${endpoint}?${query}`, { signal: AbortSignal.any([controller.signal, timeout]), cache: "no-store" })
      .then(async response => {
        const data = await response.json();
        if (!response.ok) throw new Error(reasons[data.detail] ?? "Doğrulanmış arşiv şu anda okunamadı.");
        if (!controller.signal.aborted) setResult({ query, data });
      })
      .catch(error => { if (!controller.signal.aborted) setResult({ query, error: timeout.aborted ? "Tahmin isteği zaman aşımına uğradı." : error.message }); });
    return () => controller.abort();
  }, [endpoint, query]);
  return result?.query === query ? result : undefined;
}

export function DailyPredictions({ match }: { match?: DailyMatch }) {
  const [league, setLeague] = useState(match?.league ?? "de.bl1");
  const [season, setSeason] = useState(match?.season ?? "2026-2027");
  const [evaluationQuery, setEvaluationQuery] = useState("");
  const preview = useReport<Preview>("probabilities", match ? dailyQuery(match).toString() : "");
  const evaluation = useReport<Evaluation>("model-evaluation", evaluationQuery);
  const report = preview?.data;
  return <section className={styles.root} aria-labelledby="prediction-v3-title">
    <header className={styles.hero}><h2 id="prediction-v3-title">Günlük maç modeli</h2></header>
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
              <p>Kalibrasyon eşiklerini geçen istatistiksel analiz. Yayın kaydı yok.</p>
              <dl className={advanced.facts}>{Object.entries(report.probabilities).map(([market, values]) =>
                <div key={market}><dt>{markets[market]}</dt><dd>{Object.entries(values).map(([key, value]) =>
                  `${selections[key] ?? key} %${number.format(value)}`).join(" · ")}</dd></div>)}</dl>
            </> : <p role="status">{reasons[report.status] ?? "Model çıktısı bulunamadı."}</p>}
          </>}
      </article>
      <article className={styles.card}>
        <h2>Tahmin geçmişi</h2><p>Doğrulanmış V3 maç öncesi yayın kaydı bulunmuyor.</p>
      </article>
      <article className={styles.card}>
        <h2>Model performansı</h2>
        <form onSubmit={event => { event.preventDefault(); setEvaluationQuery(new URLSearchParams({ league, season }).toString()); }}>
          <div className={styles.controls}>
            <label>Performans ligi<select value={league} onChange={event => { setLeague(event.target.value); setEvaluationQuery(""); }}>
              {archiveLeagues.map((value, index) => <option key={value} value={value}>{leagueNames[index]}</option>)}
            </select></label>
            <label>Performans sezonu<select value={season} onChange={event => { setSeason(event.target.value); setEvaluationQuery(""); }}>
              {archiveSeasons.map(value => <option key={value}>{value}</option>)}
            </select></label>
          </div>
          <button type="submit">Değerlendirme durumunu göster</button>
        </form>
        {evaluationQuery && (!evaluation ? <p role="status">Doğrulanmış kayıtlar okunuyor…</p> : evaluation.error
          ? <p role="alert">{evaluation.error}</p> : evaluation.data && <p role="status">
            {evaluation.data.model_version} · Değerlendirilen {evaluation.data.evaluated}/{evaluation.data.sample_size}.
            Maç öncesi yayın kanıtı bulunmadığı için Brier, Log Loss, kalibrasyon ve isabet oranı hesaplanamadı.
          </p>)}
      </article>
    </div>
  </section>;
}
