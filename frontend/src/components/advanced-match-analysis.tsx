"use client";

import { FormEvent, useEffect, useState } from "react";
import { archiveLeagues, archiveSeasons } from "@/lib/archive-scope";
import { formatMatchTime } from "@/lib/matches";
import { dailyQuery, isCupLeague, type DailyMatch } from "@/lib/daily-analysis-link";
import styles from "./r2-learning.module.css";
import advanced from "./advanced-match-analysis.module.css";
import { AnalysisNotice, WindowCard, formWindows, type Technical } from "./team-analysis-card";
import { EvaluationCard, MatchBanner, MatchDashboard } from "./advanced-match-dashboard";
import { AnalysisProgress } from "./analysis-progress";

const leagues = ["Bundesliga", "Premier League", "La Liga", "Ligue 1", "Serie A", "Belçika Pro League", "Süper Lig"];
const tabs = ["Genel Analiz", "Takım Formu", "Gol İstatistikleri", "Ev / Deplasman", "Takım Karşılaştırması"] as const;
const indicators = { form: "Son 5 maç formu", venue: "Ev / deplasman", attack: "Gol üretimi", defense: "Savunma" };
const edgeLabels = { HOME_EDGE: "Ev sahibi önde", AWAY_EDGE: "Deplasman takımı önde", NET_AVANTAJ_YOK: "Net avantaj yok" };
const messages: Record<string, string> = {
  INSUFFICIENT_DATA: "Karşılaştırma için yeterli sayıda skorlu maç yok.",
  INSUFFICIENT_TEMPORAL_EVIDENCE: "Yeterli skorun maç tarihinden önce erişilebilir olduğu kanıtlanamadı.",
  BLOCKED_SOURCE_LICENSE: "Bu sezon için kaynak lisansı arşiv analizine izin vermiyor.",
  WAITING_FOR_SOURCE: "Bu sezon için doğrulanmış fikstür kaynağı bekleniyor.",
  VERIFIED_ARCHIVE_UNAVAILABLE: "Doğrulanmış R2 arşivi şu anda okunamadı.",
  ANALYSIS_CONFIGURATION_UNAVAILABLE: "Değerlendirme ağırlıkları şu anda kullanılamıyor.",
  INVALID_HISTORICAL_CUTOFF: "Bugünü veya geçmiş bir tarihi seçin.",
  VERIFIED_FIXTURE_NOT_FOUND: "Seçilen maç doğrulanmış arşivle eşleşmedi.",
};
const number = new Intl.NumberFormat("tr-TR", { maximumFractionDigits: 2 });
const percent = new Intl.NumberFormat("tr-TR", { style: "percent", maximumFractionDigits: 1 });
const formLabels: Record<string, string> = { W: "G", D: "B", L: "M" };

type Sample = { matches: number; first_date: string | null; last_date: string | null;
  latest_observation?: string | null; source_urls?: string[] };
type Form = Sample & { wins?: number; draws?: number; losses?: number; points_per_match?: number;
  goals_for?: number; goals_against?: number; total_goals_per_match?: number; goal_difference?: number;
  clean_sheet_rate?: number; scoreless_rate?: number; form?: string[] };
type Rate = { hits: number; matches: number; rate: number | null };
type TechMetric = { status?: string; sample_size?: number; missing?: number; total?: number | null; average?: number | null };
type TechWindow = {
  matches?: number;
  corners_for?: TechMetric;
  corners_against?: TechMetric;
  first_half_corners_for?: TechMetric;
  first_half_corners_against?: TechMetric;
  yellow_cards?: TechMetric;
  red_cards?: TechMetric;
};
type Team = { team: string; technical?: Technical;
  technical_windows?: Record<string, TechWindow>;
  technical_venue?: { home?: TechWindow; away?: TechWindow };
  technical_venue_windows?: Record<string, { home?: TechWindow; away?: TechWindow }>;
  form: Form; windows: Record<string, Form>; home: Form; away: Form;
  coverage: { unscored: number; unproven: number; requested: number; used: number; eligible?: number };
  goal_trends: Sample & { total_goals: Record<string, { over: Rate; under: Rate }>;
    both_teams_score: { yes: Rate; no: Rate }; team_goals_over: Record<string, Rate>;
    half_time: Form & { status: string } } };
type Report = { status: string; cutoff: string; mode: string; teams: [Team, Team];
  match?: { kickoff_time?: string | null };
  european_history_status?: string; partial?: boolean;
  analysis_delivery?: "SNAPSHOT" | "COMPUTED"; model_version?: string; generated_at?: string;
  source_evidence?: { fixture_revision?: string | null; input_revisions?: string[] };
  ai_commentary?: { model: string; sections: Record<string, { evidence_id: string; text: string }[]> } | null;
  assessment: { advantage: keyof typeof edgeLabels; scores: [number, number]; gap: number; edge_threshold: number;
    weights: Record<keyof typeof indicators, number>; components: Record<keyof typeof indicators, number>[];
    stronger_indicators: (keyof typeof indicators)[][] } | null };
type Initial = { league: string; season: string; day?: string; home: string; away: string };

function format(value?: number, formatter = number) {
  return value === undefined ? "—" : formatter.format(value);
}

function evidence(sample: Sample) {
  return sample.matches ? `n=${sample.matches} · ${sample.first_date} – ${sample.last_date}` : "n=0";
}

function FormCard({ title, sample }: { title: string; sample: Form }) {
  return <article className={styles.card}>
    <h3>{title}</h3><p className={styles.muted}>{evidence(sample)}</p>
    {sample.form && <>
      <ol className={advanced.form} aria-label="Yeniden eskiye maç sonuçları">
        {sample.form.map((value, index) => <li key={index} data-result={value}>{formLabels[value]}</li>)}
      </ol>
      <p>{sample.wins} G · {sample.draws} B · {sample.losses} M</p>
      <dl className={advanced.facts}>
        <div><dt>Puan / maç</dt><dd>{format(sample.points_per_match)}</dd></div>
        <div><dt>Atılan / yenen gol ort.</dt><dd>{format(sample.goals_for)} / {format(sample.goals_against)}</dd></div>
        <div><dt>Toplam gol / maç</dt><dd>{format(sample.total_goals_per_match)}</dd></div>
        <div><dt>Gol farkı</dt><dd>{format(sample.goal_difference)}</dd></div>
        <div><dt>Gol yemeden</dt><dd>{format(sample.clean_sheet_rate, percent)}</dd></div>
        <div><dt>Gol atamadan</dt><dd>{format(sample.scoreless_rate, percent)}</dd></div>
      </dl>
    </>}
  </article>;
}

function RateLine({ label, item }: { label: string; item: Rate }) {
  return <li><span>{label}</span><strong>{item.rate === null ? "—" : percent.format(item.rate)} · n={item.matches}</strong></li>;
}

function Goals({ team }: { team: Team }) {
  const trend = team.goal_trends;
  return <article className={styles.card}>
    <h3>{team.team}</h3><p className={styles.muted}>{evidence(trend)}</p>
    {trend.matches < team.coverage.requested ? <p className={styles.insufficient}>Yetersiz veri · {trend.matches} doğrulanmış maç bulundu.</p> : <ul className={advanced.rates}>
      {Object.entries(trend.total_goals).flatMap(([threshold, item]) => [
        <RateLine key={`${threshold}+`} label={`${threshold} Üst`} item={item.over} />,
        <RateLine key={`${threshold}-`} label={`${threshold} Alt`} item={item.under} />,
      ])}
      <RateLine label="Karşılıklı gol var" item={trend.both_teams_score.yes} />
      <RateLine label="Karşılıklı gol yok" item={trend.both_teams_score.no} />
      {Object.entries(trend.team_goals_over).map(([threshold, item]) =>
        <RateLine key={threshold} label={`Takım ${threshold} Üst`} item={item} />)}
    </ul>}
    {trend.half_time.status === "AVAILABLE"
      ? <p>İlk yarı · {trend.half_time.wins} G · {trend.half_time.draws} B · {trend.half_time.losses} M · {evidence(trend.half_time)}</p>
      : <p>Doğrulanmış devre skoru bulunamadı.</p>}
  </article>;
}

function toMetric(m?: TechMetric) {
  if (!m || !m.sample_size || m.average === null || m.average === undefined) return null;
  return { average: m.average, matches: m.sample_size, total: m.total ?? undefined };
}

function withWindowTechnical(team: Team, windowSize: string): Team {
  const metrics = (tw?: TechWindow) => ({
    corners_for: toMetric(tw?.corners_for),
    corners_against: toMetric(tw?.corners_against),
    yellow_cards: toMetric(tw?.yellow_cards),
    red_cards: toMetric(tw?.red_cards),
  });
  const windows: NonNullable<Technical["windows"]> = { ...team.technical?.windows };
  for (const size of formWindows) {
    const tw = team.technical_windows?.[String(size)];
    if (!tw) continue;
    const overall = metrics(tw);
    const venue = team.technical_venue_windows?.[String(size)];
    if (!Object.values(overall).some(Boolean) && !venue) continue;
    const previous = windows[size];
    windows[size] = {
      fixtures: tw.matches ?? 0,
      metrics: Object.values(overall).some(Boolean) ? overall : previous?.metrics ?? overall,
      home: venue?.home ? metrics(venue.home) : previous?.home ?? {},
      away: venue?.away ? metrics(venue.away) : previous?.away ?? {},
    };
  }
  if (!Object.keys(windows).length) return team;
  const selected = windows[Number(windowSize) as 5 | 10 | 20]?.metrics;
  return { ...team, technical: {
    ...team.technical,
    status: Object.values(windows).some(w => Object.values(w.metrics).some(Boolean) ||
      Object.values(w.home).some(Boolean) || Object.values(w.away).some(Boolean)) ? "AVAILABLE" : "NOT_AVAILABLE",
    metrics: selected ?? team.technical?.metrics,
    windows,
  } };
}

function TechnicalSummaryLine({ label, metric }: { label: string; metric?: TechMetric }) {
  if (!metric || !metric.sample_size || metric.average === null || metric.average === undefined) {
    return <span>{label}: Veri yok</span>;
  }
  return <span>{label}: {format(metric.average)} (n={metric.sample_size})</span>;
}

function Evidence({ team, venue }: { team: Team; venue: Form }) {
  const samples = [team.form, team.windows["5"], venue];
  const sources = [...new Set(samples.flatMap(sample => sample.source_urls ?? []))];
  return <article className={styles.card}>
    <h3>{team.team}</h3>
    <p>{evidence(team.form)} · {team.coverage.requested} maç istendi</p>
    <p>Skorsuz fikstür {team.coverage.unscored} · Zaman kanıtı dışındaki skor {team.coverage.unproven}</p>
    {team.form.latest_observation && <p>Arşiv gözlemi {team.form.latest_observation}</p>}
    {sources.length > 0 && <ul className={styles.coverage}>{sources.map((source, index) =>
      <li key={source}><a href={source} target="_blank" rel="noreferrer">Doğrulanmış kaynak {index + 1}</a></li>
    )}</ul>}
  </article>;
}

function Assessment({ report }: { report: Report }) {
  const result = report.assessment;
  if (!result) return null;
  return <article className={styles.card}>
    <h2>{edgeLabels[result.advantage]}</h2>
    <p>İstatistiksel değerlendirme puanı. Avantaj eşiği {result.edge_threshold} puan.</p>
    <div className={styles.comparison}>{report.teams.map((team, index) =>
      <section key={team.team}>
        <h3>{team.team} · {format(result.scores[index])} puan</h3>
        <p>{result.stronger_indicators[index].length
          ? `Göreli güçlü yönler · ${result.stronger_indicators[index].map(key => indicators[key]).join(", ")}`
          : "Bu göstergelerde rakibinden üstün olduğu alan yok."}</p>
        <dl className={advanced.facts}>{(Object.keys(indicators) as (keyof typeof indicators)[]).map(key => {
          const sample = key === "venue" ? (index === 0 ? team.home : team.away) : team.windows["5"];
          return <div key={key}><dt>{indicators[key]} · {percent.format(result.weights[key])} ağırlık</dt>
            <dd>{format(result.components[index][key])} puan <small>{evidence(sample)}</small></dd></div>;
        })}</dl>
      </section>)}</div>
  </article>;
}

async function read<T>(path: string, query: URLSearchParams, signal: AbortSignal, timeoutMs = 15000): Promise<T> {
  const timeout = AbortSignal.timeout(timeoutMs);
  try {
    return await readAnalysis<T>(path, query, AbortSignal.any([signal, timeout]));
  } catch (error) {
    if (timeout.aborted) throw new Error("Analiz isteği zaman aşımına uğradı.");
    throw error;
  }
}

async function readAnalysis<T>(path: string, query: URLSearchParams, signal: AbortSignal): Promise<T> {
  const response = await fetch(`/api/v1/analysis/${path}?${query}`, { cache: "no-store", signal });
  if (!response.ok) {
    const error = await response.json().catch(() => null);
    throw new Error(messages[error?.detail] ?? "Analiz için arşiv isteği tamamlanamadı.");
  }
  return response.json();
}

export function AdvancedMatchAnalysis({ initial, daily }: { initial: Initial; daily?: DailyMatch }) {
  const [league, setLeague] = useState(daily?.league ?? initial.league);
  const [season, setSeason] = useState(daily?.season ?? initial.season);
  const [home, setHome] = useState(daily?.home ?? initial.home);
  const [away, setAway] = useState(daily?.away ?? initial.away);
  const [mode, setMode] = useState(!daily && initial.day ? "historical" : "current");
  const [before, setBefore] = useState(initial.day ?? "");
  const [last, setLast] = useState(daily && !isCupLeague(daily.league) ? "10" : "5");
  const [cupScope, setCupScope] = useState<"all" | "domestic" | "european">("all");
  const [tab, setTab] = useState(0);
  const [names, setNames] = useState<{ scope: string; teams: string[] }>();
  const [catalogError, setCatalogError] = useState<{ scope: string; message: string }>();
  const [submitted, setSubmitted] = useState({ query: "", attempt: 0 });
  const [result, setResult] = useState<{ request: typeof submitted; report?: Report; error?: string }>();
  const [dailyEnabled, setDailyEnabled] = useState(Boolean(daily));
  const [retry, setRetry] = useState(0);
  const [dailyResult, setDailyResult] = useState<{ report?: Report; error?: string }>();
  const [catalogRequested, setCatalogRequested] = useState(!daily);
  const [extras, setExtras] = useState<{ technical: string; commentary: string }>({ technical: "", commentary: "" });
  const scope = `${league}/${season}`;
  const blocked = league === "tr.1" && season >= "2026-2027" ? "BLOCKED_SOURCE_LICENSE"
    : season === "2027-2028" ? "WAITING_FOR_SOURCE" : "";
  const cup = isCupLeague(league);
  const catalogReady = names?.scope === scope;
  const teams = catalogReady ? names.teams : dailyEnabled && daily ? [home, away] : [];
  const ready = !blocked && catalogReady && teams.includes(home) && teams.includes(away) && home !== away &&
    (mode !== "historical" || Boolean(before));
  const query = new URLSearchParams({ league, season, home_team: home, away_team: away, mode, last, include_technical: "true" });
  if (mode === "historical") query.set("before", before);
  const current = query.toString();
  const active = submitted.query === current && ready;
  const report = dailyEnabled ? dailyResult?.report : active && result?.request === submitted ? result.report : undefined;
  const error = dailyEnabled ? dailyResult?.error : active && result?.request === submitted ? result.error : undefined;

  useEffect(() => {
    if (!daily || !dailyEnabled || blocked) return;
    const controller = new AbortController();
    const query = dailyQuery(daily);
    if (cup) {
      query.set("scope", cupScope);
      query.set("last", last);
      setDailyResult(undefined);
    }
    setExtras({ technical: "", commentary: "" });
    query.set("include_technical", "false");
    query.set("include_commentary", "false");
    read<Report>("v3/daily-match", query, controller.signal, 30000)
      .then(report => {
        if (controller.signal.aborted) return;
        setHome(report.teams[0].team);
        setAway(report.teams[1].team);
        setDailyResult({ report });
        if (cup) return;
        setExtras({ technical: "loading", commentary: "loading" });
        const loadExtra = async (kind: "technical" | "commentary") => {
          const extraQuery = new URLSearchParams(query);
          extraQuery.set(kind === "technical" ? "include_technical" : "include_commentary", "true");
          try {
            const extra = await read<Report>("v3/daily-match", extraQuery, controller.signal, 30000);
            if (controller.signal.aborted) return;
            if (extra.cutoff !== report.cutoff || extra.teams.length !== 2 ||
                extra.teams.some((team, index) => team.team !== report.teams[index].team)) {
              throw new Error("ANALYSIS_SCOPE_CHANGED");
            }
            setDailyResult(previous => {
              if (!previous?.report) return previous;
              const base = previous.report;
              return { report: kind === "technical" ? { ...base, teams: [
                { ...base.teams[0], technical: extra.teams[0].technical ?? base.teams[0].technical },
                { ...base.teams[1], technical: extra.teams[1].technical ?? base.teams[1].technical },
              ] } : { ...base, ai_commentary: extra.ai_commentary } };
            });
            setExtras(previous => ({ ...previous, [kind]: "done" }));
          } catch {
            if (!controller.signal.aborted) setExtras(previous => ({ ...previous, [kind]: "error" }));
          }
        };
        void loadExtra("technical");
        void loadExtra("commentary");
      })
      .catch(error => { if (!controller.signal.aborted) setDailyResult({ error: error.message }); });
    return () => controller.abort();
  }, [blocked, cup, cupScope, last, daily, dailyEnabled, retry]);

  useEffect(() => {
    if (blocked || cup || (dailyEnabled && !catalogRequested)) return;
    const controller = new AbortController();
    read<{ teams: string[] }>("r2/teams", new URLSearchParams({ league, season }), controller.signal)
      .then(data => { if (!controller.signal.aborted) {
        setCatalogError(undefined);
        setNames({ scope, teams: data.teams });
      } })
      .catch(error => { if (!controller.signal.aborted) setCatalogError({ scope, message: error.message }); });
    return () => controller.abort();
  }, [blocked, cup, dailyEnabled, catalogRequested, league, scope, season, retry]);

  useEffect(() => {
    if (!active) return;
    const controller = new AbortController();
    read<Report>("v2/match-comparison", new URLSearchParams(submitted.query), controller.signal)
      .then(report => { if (!controller.signal.aborted) setResult({ request: submitted, report }); })
      .catch(error => { if (!controller.signal.aborted) setResult({ request: submitted, error: error.message }); });
    return () => controller.abort();
  }, [active, submitted]);

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (ready) {
      setDailyEnabled(false);
      setSubmitted(previous => ({ query: current, attempt: previous.attempt + 1 }));
    }
  }

  const matchup: [string, string] | undefined = report
    ? [report.teams[0].team, report.teams[1].team] : home && away ? [home, away] : undefined;
  const cupNames: Record<string,string> = {"uefa.cl":"Şampiyonlar Ligi","uefa.el":"Avrupa Ligi","uefa.ecl":"Konferans Ligi"};
  const context = [cupNames[league] ?? leagues[archiveLeagues.findIndex(key => key === league)], season,
    dailyEnabled ? daily?.day : before].filter(Boolean).join(" · ");
  const advantage = report?.assessment ? edgeLabels[report.assessment.advantage] : undefined;

  return <section className={`${styles.root} ${advanced.analysisRoot}`} aria-labelledby="analysis-v2-heading">
    <MatchBanner teams={matchup} context={context} kickoff={dailyEnabled && daily
      ? report?.match?.kickoff_time ? formatMatchTime(report.match.kickoff_time) + " TSİ" : "Kesin başlama saati arşivde yok."
      : undefined} />
    {cup ? <div>
      <label>Kapsam<select value={cupScope} onChange={event => setCupScope(event.target.value as typeof cupScope)}>
        <option value="all">Tüm maçlar</option><option value="domestic">Yerel lig</option><option value="european">Avrupa kupaları</option>
      </select></label>
      <p role="status">UEFA geçmişi arşivde mevcut değil. Yerel lig geçmişi ayrı kaynak olarak gösterilir. Bu güncel betimleyici analiz geçmişteki maç öncesi tahmin değildir; fikstür yeniden doğrulanmadı.</p>
      {report?.partial && <p role="status">Bazı arşiv parçaları veya takım kimlikleri doğrulanamadı; gösterilen kapsam kısmi.</p>}
    </div> : <details className={advanced.disclosure} open={!dailyEnabled} onToggle={event => { if (event.currentTarget.open) setCatalogRequested(true); }}>
    <summary>Maç ve analiz seçimi</summary>
    <form onSubmit={submit} onChange={() => setDailyEnabled(false)}>
      <div className={styles.controls}>
        <label>Lig<select value={league} onChange={event => { setLeague(event.target.value); setHome(""); setAway(""); }}>
          {archiveLeagues.map((key, index) => <option key={key} value={key}>{leagues[index]}</option>)}
        </select></label>
        <label>Sezon<select value={season} onChange={event => { setSeason(event.target.value); setHome(""); setAway(""); }}>
          {archiveSeasons.map(value => <option key={value}>{value}</option>)}
        </select></label>
        <label>Ev sahibi<select value={teams.includes(home) ? home : ""} disabled={!catalogReady || Boolean(blocked)} onChange={event => setHome(event.target.value)}>
          <option value="">Takım seçin</option>{teams.map(team => <option key={team} disabled={team === away}>{team}</option>)}
        </select></label>
        <label>Deplasman<select value={teams.includes(away) ? away : ""} disabled={!catalogReady || Boolean(blocked)} onChange={event => setAway(event.target.value)}>
          <option value="">Takım seçin</option>{teams.map(team => <option key={team} disabled={team === home}>{team}</option>)}
        </select></label>
        <label>Örneklem<select value={last} onChange={event => setLast(event.target.value)}>
          {[5, 10, 20].map(value => <option key={value} value={value}>Son {value} maç</option>)}
        </select></label>
        <label>Analiz modu<select value={mode} onChange={event => setMode(event.target.value)}>
          <option value="current">Güncel betimleyici</option><option value="historical">Tarihsel maç öncesi</option>
        </select></label>
        {mode === "historical" && <label>Maç tarihi<input type="date" value={before} onChange={event => setBefore(event.target.value)} required /></label>}
      </div>
      {dailyEnabled && <button type="button" onClick={() => setDailyEnabled(false)}>Takım listesini aç</button>}
      <button type="submit" disabled={!ready}>Analiz et</button>
    </form>
    {blocked ? <p role="status">{messages[blocked]}</p> : catalogError?.scope === scope
      ? <p role="alert">{catalogError.message} <button type="button" onClick={() => { setCatalogError(undefined); setRetry(value => value + 1); }}>Yeniden dene</button></p> : names?.scope !== scope
        ? <p role="status">Takım listesi okunuyor…</p> : !teams.length
          ? <p role="status">Bu sezonda arşivlenmiş takım bulunamadı.</p> : null}
    </details>}
    <nav aria-label="Gelişmiş analiz bölümleri" className={advanced.tabs}>
      {tabs.map((title, index) => <button key={title} type="button" aria-pressed={tab === index} onClick={() => setTab(index)}>{title}</button>)}
    </nav>
    <AnalysisProgress key={dailyEnabled ? `daily:${daily?.matchId}:${retry}:${cup ? cupScope + ":" + last : ""}` : `manual:${submitted.attempt}`}
      pending={!report && !error && (active || (dailyEnabled && !blocked))} complete={Boolean(report)} error={error}
      onCancel={() => { if (cup) { setDailyResult({error: "Analiz iptal edildi."}); return; } setDailyEnabled(false); setSubmitted(previous => ({ ...previous, query: "" })); }}
      onRetry={() => {
        if (dailyEnabled) { setDailyResult(undefined); setRetry(value => value + 1); }
        else setSubmitted(previous => ({ ...previous, attempt: previous.attempt + 1 }));
      }}>
    {!report ? <p role="status">
      {dailyEnabled && !blocked ? "Hazır analiz aranıyor. Gerekirse doğrulanmış verilerden hesaplanacak…"
        : active ? "Doğrulanmış skorlar okunuyor…" : "Takımları seçip analizi çalıştırın."}
    </p> : <>
      {report.status !== "AVAILABLE" && (tab !== 0 || report.status !== "INSUFFICIENT_DATA") && messages[report.status] &&
        <p className={advanced.status} role="status">{messages[report.status]}</p>}
      {dailyEnabled && !cup && (extras.technical === "loading" || extras.commentary === "loading") && <p role="status">Korner, kart ve arşivlenmiş AI verileri ayrı olarak okunuyor.</p>}
      {dailyEnabled && !cup && (extras.technical === "error" || extras.commentary === "error") && <p role="status">Bazı ek veriler okunamadı. Temel analiz korunuyor.</p>}
      {tab === 0 && <MatchDashboard key={`${matchup?.join("\u0000")}:${last}`}
        teams={[withWindowTechnical(report.teams[0], last), withWindowTechnical(report.teams[1], last)]}
        scores={report.assessment?.scores}
        selectedSize={cup ? Number(last) as 5 | 10 | 20 : undefined}
        onSizeChange={cup ? size => setLast(String(size)) : undefined}
        advantage={advantage} commentary={report.ai_commentary} />}
      {tab === 1 && <div className={styles.comparison}>{report.teams.map(team =>
        <section className={styles.stack} key={team.team}><h2>{team.team}</h2>
          {formWindows.map(size => {
            const tw = team.technical_windows?.[String(size)];
            return <div key={size}>
              <WindowCard size={size} sample={team.windows[size]} />
              {tw && <p className={styles.muted}>
                <TechnicalSummaryLine label="Korner" metric={tw.corners_for} /> ·{" "}
                <TechnicalSummaryLine label="Yenilen korner" metric={tw.corners_against} /> ·{" "}
                <TechnicalSummaryLine label="Sarı kart" metric={tw.yellow_cards} /> ·{" "}
                <TechnicalSummaryLine label="Kırmızı kart" metric={tw.red_cards} />
              </p>}
            </div>;
          })}</section>)}</div>}
      {tab === 2 && <>
        <p>Geçmiş gerçekleşme oranları · normal süre skorları</p>
        <div className={styles.comparison}>{report.teams.map(team => <Goals key={team.team} team={team} />)}</div>
      </>}
      {tab === 3 && <div className={styles.comparison}>{report.teams.map((team, index) => {
        const venue = index === 0 ? team.home : team.away;
        const venueTech = index === 0 ? team.technical_venue?.home : team.technical_venue?.away;
        return <div key={team.team}>
          <FormCard title={`${team.team} · ${index === 0 ? "İç saha" : "Deplasman"}`} sample={venue} />
          {venueTech && <p className={styles.muted}>
            <TechnicalSummaryLine label="Korner" metric={venueTech.corners_for} /> ·{" "}
            <TechnicalSummaryLine label="Sarı kart" metric={venueTech.yellow_cards} /> ·{" "}
            <TechnicalSummaryLine label="Kırmızı kart" metric={venueTech.red_cards} />
          </p>}
          {venue.points_per_match !== undefined && <label className={advanced.meter}>
            Puan / maç <meter min={0} max={3} value={venue.points_per_match}>{venue.points_per_match}</meter></label>}
        </div>;
      })}</div>}
      {tab === 4 && <>
        <EvaluationCard teams={report.teams} scores={report.assessment?.scores} label={advantage} />
        <div className={styles.comparison}>{report.teams.map(team =>
          <section key={team.team}><h3>{team.team}</h3><WindowCard size={team.coverage.requested} sample={team.form} /></section>)}</div>
      </>}
      <details className={advanced.disclosure}>
        <summary>Kaynak, örneklem ve teknik detaylar</summary>
        <div className={advanced.metadata}>
          <div className={styles.muted}>
            <p>{report.analysis_delivery === "SNAPSHOT" ? "Hazır arşiv analizi" : "İstek üzerine hesaplandı"}
              {report.model_version && ` · Model ${report.model_version}`}
              {report.generated_at && <> · Üretim <time dateTime={report.generated_at}>
                {new Date(report.generated_at).toLocaleString("tr-TR", { timeZone: "Europe/Istanbul" })}
              </time></>}
            </p>
            <p>{cup ? "Doğrulanmış R2 yerel lig kaynakları · UEFA arşivi mevcut değil" : "Doğrulanmış R2 kaynakları"}
              {report.source_evidence?.fixture_revision && ` · Fikstür sürümü ${report.source_evidence.fixture_revision.slice(0, 12)}`}
              {report.source_evidence?.input_revisions?.length
                ? ` · Girdi sürümü ${report.source_evidence.input_revisions.map(revision => revision.slice(0, 12)).join(", ")}` : ""}
              {report.teams.map(team => ` · ${team.team} n=${team.coverage.eligible ?? team.coverage.used}`)}
            </p>
            <p>Kesim {report.cutoff} · {report.mode === "historical" ? "Maç öncesi veri kesimi · betimleyici analiz" : "Güncel betimleyici"}</p>
            {report.ai_commentary && <p>AI modeli {report.ai_commentary.model} · Arşivden</p>}
          </div>
          <AnalysisNotice />
          <div className={styles.comparison}>{report.teams.map((team, index) =>
            <Evidence key={team.team} team={team} venue={index === 0 ? team.home : team.away} />)}</div>
          <Assessment report={report} />
        </div>
      </details>
    </>}
    </AnalysisProgress>
  </section>;
}
