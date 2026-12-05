"use client";

import { useEffect, useState } from "react";

const marketLabels = {
  "1X2": { label: "Maç sonucu", selections: { "1": "1", X: "X", "2": "2" } },
  OVER_UNDER_2_5: { label: "2,5 gol", selections: { UNDER: "Alt", OVER: "Üst" } },
  BTTS: { label: "KG", selections: { YES: "Var", NO: "Yok" } },
};

type MarketName = keyof typeof marketLabels;
type Market = { selection: string; probability: number };
type Prediction = {
  match_id: string;
  source_match_id: string;
  league: string;
  day: string;
  kickoff: string | null;
  publication_status: string;
  prediction_status: string;
  display_status?: string;
  markets: Partial<Record<MarketName, Market>>;
  ai_summary: string | null;
  statistics: { windows: { "5"?: { status: string; goals_for?: number } } }[];
};
type Report = {
  day: string;
  matches: Prediction[];
  blocked_leagues: { league_id: string; reason: string }[];
  failures: { league_id: string; reason: string }[];
};
type Response = { report?: Report; error?: true };

const requests = new Map<string, Promise<Report>>();

function readDay(day: string) {
  const pending = requests.get(day);
  if (pending) return pending;
  const request = fetch("/api/v1/predictions/bulletin?" + new URLSearchParams({ day }), {
    cache: "no-store", signal: AbortSignal.timeout(24000),
  }).then(async response => {
    if (!response.ok) throw new Error("PREDICTIONS_UNAVAILABLE");
    const report: Report = await response.json();
    if (report.day !== day || !Array.isArray(report.matches) || !Array.isArray(report.blocked_leagues) ||
        !Array.isArray(report.failures)) throw new Error("INVALID_PREDICTION_SCOPE");
    return report;
  }).finally(() => requests.delete(day));
  requests.set(day, request);
  return request;
}

export function inPredictionWindow(day: string, today: string) {
  const distance = (Date.parse(day) - Date.parse(today)) / 86400000;
  return distance >= -3 && distance <= 14;
}

export function useBulletinPredictions(days: string[], refresh: number) {
  const scope = [...new Set(days)].sort().join(",");
  const [state, setState] = useState<{ refresh: number; responses: Record<string, Response> }>({
    refresh, responses: {},
  });
  useEffect(() => {
    if (!scope) return;
    let active = true;
    for (const day of scope.split(",")) {
      const save = (value: Response) => {
        if (active) setState(previous => ({
          refresh, responses: { ...(previous.refresh === refresh ? previous.responses : {}), [day]: value },
        }));
      };
      void readDay(day).then(report => save({ report }), () => save({ error: true }));
    }
    return () => { active = false; };
  }, [scope, refresh]);
  return state.refresh === refresh ? state.responses : {};
}

const statuses: Record<string, string> = {
  AWAITING_ANALYSIS: "Analiz verisi hazırlanıyor",
  INSUFFICIENT_DATA: "Yetersiz veri",
  MODEL_NOT_CALIBRATED: "Model kalibre edilmedi",
  HISTORY_UNAVAILABLE: "Analiz kaynağına ulaşılamadı",
  KICKOFF_UNVERIFIED: "Başlama saati doğrulanamadı",
  NO_PREMATCH_RECORD: "Doğrulanmış maç önü tahmini yok",
  PREMATCH_WINDOW_CLOSED: "Maç önü tahmin süresi doldu",
  STATISTICAL_ONLY: "İstatistiksel analiz",
  BLOCKED_SOURCE_LICENSE: "Kaynak / lisans engeli",
};

export function BulletinPrediction({ response, day, league, matchId, kickoff, outsideWindow, blocked, linkLabel }: {
  response?: Response;
  day: string;
  league: string;
  matchId: string;
  kickoff?: string | null;
  outsideWindow?: boolean;
  blocked?: boolean;
  linkLabel?: string;
}) {
  const report = response?.report;
  const prediction = report?.matches.find(row => row.day === day && row.league === league &&
    (row.match_id === matchId || (league === "de.bl1" && matchId === "openligadb:" + row.source_match_id && row.kickoff)));
  const licensed = blocked || report?.blocked_leagues.some(row => row.league_id === league && row.reason === "BLOCKED_SOURCE_LICENSE");
  const sourceMissing = report?.failures.some(row => row.league_id === league || row.league_id === "all");
  const kickoffTime = Date.parse(prediction?.kickoff ?? "");
  const [clock, setClock] = useState(0);
  useEffect(() => {
    const remaining = kickoffTime - Date.now();
    if (!(remaining > 0) || prediction?.prediction_status !== "CALIBRATED") return;
    const timer = window.setTimeout(() => setClock(Date.now()), remaining);
    return () => window.clearTimeout(timer);
  }, [kickoffTime, prediction?.prediction_status]);
  const closed = kickoffTime <= Math.max(clock, Date.now());
  const proof = prediction?.prediction_status === "CALIBRATED" && !closed &&
    (!kickoff || Date.parse(kickoff) === kickoffTime);
  const selections = proof ? (Object.keys(marketLabels) as MarketName[]).flatMap(key => {
    const market = prediction.markets[key];
    if (!market || !Number.isFinite(market.probability) || market.probability < 0 || market.probability > 1) return [];
    const { label, selections } = marketLabels[key];
    const selection = (selections as Record<string, string>)[market.selection];
    return selection ? [{ key, label, selection, probability: market.probability }] : [];
  }) : [];
  const status = licensed ? "Kaynak / lisans engeli"
    : !league.startsWith("uefa.") && !response && !outsideWindow ? statuses.AWAITING_ANALYSIS
    : response?.error ? "Tahmin verisine ulaşılamadı"
    : prediction?.prediction_status === "CALIBRATED" && closed ? statuses.PREMATCH_WINDOW_CLOSED
    : prediction ? statuses[prediction.display_status ?? prediction.prediction_status] ?? statuses.NO_PREMATCH_RECORD
    : sourceMissing || league.startsWith("uefa.") ? "Tahmin kaynağı doğrulanamadı"
    : statuses.NO_PREMATCH_RECORD;
  const form = prediction?.statistics?.map(team => team.windows["5"]);
  const goals = form?.length === 2 && form.every(window => window?.status === "AVAILABLE" && Number.isFinite(window.goals_for))
    ? form.map(window => window!.goals_for!.toLocaleString("tr-TR")).join(" / ") : null;

  return <div className="bulletin-prediction">
    <strong className="bulletin-prediction-title">AI Tahmin</strong>
    {!licensed && selections.length > 0
      ? <ul className="bulletin-prediction-markets" aria-label="Kalibre edilmiş model tahminleri">
        {selections.map(market => <li key={market.key}>
          <span>{market.label} <b>{market.selection}</b></span>
          <span aria-label="Model olasılığı">{market.probability.toLocaleString("tr-TR", { style: "percent", maximumFractionDigits: 1 })}</span>
        </li>)}
      </ul>
      : <span className="bulletin-prediction-state">{status}</span>}
    {!licensed && selections.length > 0 && <span className="bulletin-prediction-note">
      {prediction?.publication_status === "PUBLISHED" ? "Yayımlanmış tahmin" : "Kalibre edilmiş önizleme"}
    </span>}
    {!licensed && prediction?.ai_summary && <p className="bulletin-prediction-note">{prediction.ai_summary}</p>}
    {!licensed && goals && <p className="bulletin-prediction-note">İstatistiksel önizleme · Son 5 maç gol ort. {goals}</p>}
    {linkLabel && <span className="bulletin-prediction-link" aria-hidden="true">{linkLabel} ↗</span>}
  </div>;
}
