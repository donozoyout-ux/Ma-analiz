"use client";

import { FormEvent, useEffect, useState } from "react";
import styles from "./r2-learning.module.css";

const leagues = [
  ["de.bl1", "Bundesliga"], ["en.pl", "Premier League"], ["es.1", "La Liga"], ["tr.1", "Süper Lig"],
  ["fr.1", "Ligue 1"], ["it.1", "Serie A"], ["be.1", "Belçika Pro League"],
];
const seasons = ["2024-2025", "2025-2026", "2026-2027"];
const trDate = new Intl.DateTimeFormat("tr-TR", { dateStyle: "medium", timeZone: "Europe/Istanbul" });
const trTime = new Intl.DateTimeFormat("tr-TR", {
  dateStyle: "medium", timeStyle: "short", timeZone: "Europe/Istanbul",
});
const number = new Intl.NumberFormat("tr-TR", { maximumFractionDigits: 2 });
const percent = new Intl.NumberFormat("tr-TR", { style: "percent", maximumFractionDigits: 1 });
const labels: Record<string, string> = {
  HOME_EDGE: "Ev sahibi formda önde", AWAY_EDGE: "Deplasman takımı formda önde",
  NO_EDGE: "Belirgin form farkı yok", HOME_WIN: "Ev sahibi kazandı",
  AWAY_WIN: "Deplasman takımı kazandı", DRAW: "Beraberlik",
  ALIGNED: "Uyumlu", DIVERGED: "Sonuçla ayrıştı", ABSTAINED: "Yön sinyali yok",
};
const formLabels: Record<string, string> = { W: "G", D: "B", L: "M" };

type Stats = {
  matches: number; wins?: number; draws?: number; goals_for?: number; goals_against?: number;
  win_rate?: number; draw_rate?: number; clean_sheets?: number; points_per_match?: number; form?: string[];
};
type Coverage = { team: string; sample: number; unscored: number; not_available_at_cutoff: number };
type Profile = Coverage & { last5: Stats; last10: Stats; home: Stats; away: Stats };
type Fixture = { id: string; date: string; home_team: string; away_team: string };
type Comparison = {
  status: string; reason?: string; cutoff: string; reference_cutoff: string; coverage: Coverage[];
  rule_version: string; evidence_timestamps: string[]; minimum_matches: number;
  teams?: Profile[]; expected?: string; points_gap?: number; edge_threshold?: number;
  unavailable_seasons: string[];
  fixture_in_archive: boolean;
};
type Scenario = {
  id: string; date: string; home: string; away: string; expected: string; actual: string; score: number[];
  test_result: string; sample: number[]; coverage: Coverage[]; evidence_timestamps: string[]; points_gap: number;
};
type Lessons = {
  status: string; rule_version?: string; holdout_start: string | null; excluded: number;
  scenarios: Scenario[]; summary?: Record<string, number>; unscored_targets_excluded?: number;
  excluded_reasons?: Record<string, number>;
  unavailable_seasons: string[];
};

function dateLabel(day: string) {
  return trDate.format(new Date(day));
}

function today() {
  const parts = new Intl.DateTimeFormat("en-CA", {
    timeZone: "Europe/Istanbul", year: "numeric", month: "2-digit", day: "2-digit",
  }).formatToParts(new Date());
  return ["year", "month", "day"].map(type => parts.find(part => part.type === type)?.value).join("-");
}

async function read<T>(endpoint: string, params: Record<string, string>, signal: AbortSignal): Promise<T> {
  const response = await fetch(`/api/v1/analysis/r2/${endpoint}?${new URLSearchParams(params)}`, {
    cache: "no-store", signal,
  });
  if (!response.ok) throw new Error("ARCHIVE_UNAVAILABLE");
  return response.json() as Promise<T>;
}

function CoverageList({ rows }: { rows: Coverage[] }) {
  return <ul className={styles.coverage}>{rows.map(row => <li key={row.team}>
    <strong>{row.team}</strong> · {row.sample} kullanılan maç
    {row.unscored > 0 && ` · ${row.unscored} kaynak skoru eksik`}
    {row.not_available_at_cutoff > 0 && ` · ${row.not_available_at_cutoff} skorun maç öncesi erişimi kanıtlanamadı`}
  </li>)}</ul>;
}

function ProfileCard({ team }: { team: Profile }) {
  const samples = [["Son 5", team.last5], ["Son 10", team.last10], ["İç saha", team.home], ["Deplasman", team.away]] as const;
  const show = (value: number | undefined, format = number) => value === undefined ? "—" : format.format(value);
  const attack = team.last5.goals_for ?? 0;
  const defense = team.last5.goals_against ?? 0;
  return <article className={styles.card}>
    <h3>{team.team}</h3>
    <p className={styles.form}><strong>Son 5</strong> {team.last5.form?.map(item => formLabels[item]).join(" · ")} <small>Yeniden eskiye</small></p>
    <p className={styles.form}><strong>Son 10</strong> {team.last10.form?.map(item => formLabels[item]).join(" · ")}</p>
    <div className={styles.tableScroll} tabIndex={0} role="region" aria-label={`${team.team} performans tablosu`}>
      <table><thead><tr><th scope="col">Ölçüm</th>{samples.map(([label]) => <th scope="col" key={label}>{label}</th>)}</tr></thead>
        <tbody>
          <tr><th scope="row">Maç</th>{samples.map(([label, s]) => <td key={label}>{s.matches}</td>)}</tr>
          <tr><th scope="row">Atılan / yenen gol ort.</th>{samples.map(([label, s]) =>
            <td key={label}>{show(s.goals_for)} / {show(s.goals_against)}</td>)}</tr>
          <tr><th scope="row">Galibiyet / beraberlik oranı</th>{samples.map(([label, s]) =>
            <td key={label}>{show(s.win_rate, percent)} / {show(s.draw_rate, percent)}</td>)}</tr>
          <tr><th scope="row">Gol yemeden</th>{samples.map(([label, s]) => <td key={label}>{show(s.clean_sheets)}</td>)}</tr>
          <tr><th scope="row">Puan / maç</th>{samples.map(([label, s]) => <td key={label}>{show(s.points_per_match)}</td>)}</tr>
        </tbody>
      </table>
    </div>
    <p>{attack > defense ? "Son beş maçta pozitif gol dengesi güçlü yön." :
      attack < defense ? "Son beş maçta yenen gol ortalaması daha yüksek. Savunma dengesi zayıf." :
      "Son beş maçta atılan ve yenen gol ortalamaları eşit."}
      {team.last10.matches < 10 && " Son 10 için örneklem eksik."}
    </p>
    <p className={styles.muted}>{team.home.points_per_match !== undefined && team.away.points_per_match !== undefined
      ? `İç saha ve deplasman farkı maç başına ${number.format(Math.abs(team.home.points_per_match - team.away.points_per_match))} puan. ${team.home.points_per_match > team.away.points_per_match ? "İç saha daha yüksek." : team.home.points_per_match < team.away.points_per_match ? "Deplasman daha yüksek." : "Puan ortalamaları eşit."}`
      : "Saha farkı için iki tarafta da skor örneklemi gerekiyor."}</p>
  </article>;
}

function ComparisonResult({ report }: { report: Comparison }) {
  return <div className={styles.stack} aria-live="polite">
    <section className={styles.card}>
      <h2>{report.expected ? labels[report.expected] : "Veri yetersiz"}</h2>
      <p className={styles.muted}>Maç günü sınırı {trTime.format(new Date(report.cutoff))} · Veri sınırı {trTime.format(new Date(report.reference_cutoff))}</p>
      <p className={styles.muted}>{report.fixture_in_archive ? "Fikstür arşivde kayıtlı." : "Seçili tarih, takım karşılaştırması için kullanıldı."}</p>
      {report.status === "AVAILABLE" ? <p>Son beş maçın puan ortalaması farkı {number.format(Math.abs(report.points_gap ?? 0))}. Yön sinyali için eşik {number.format(report.edge_threshold ?? 0)} puan/maç.</p>
        : <p>Takım başına en az {report.minimum_matches} uygun skor gerekli. {report.reason === "AVAILABILITY_UNPROVEN" && "R2 kayıt zamanı bazı skorların bu tarihten önce erişilebilir olduğunu kanıtlamıyor."}</p>}
      <CoverageList rows={report.coverage} />
      {report.unavailable_seasons.length > 0 && <p>Okunamayan sezonlar {report.unavailable_seasons.join(", ")}.</p>}
      <p className={styles.muted}>OpenFootball · SHA-256 doğrulamalı R2 · Kaynak bildirimi · {report.rule_version}</p>
    </section>
    {report.teams && <div className={styles.comparison}>{report.teams.map(team => <ProfileCard key={team.team} team={team} />)}</div>}
  </div>;
}

function LessonResults({ report }: { report: Lessons }) {
  return <div className={styles.stack} aria-live="polite">
    <section className={styles.card}>
      <h2>{report.status === "AVAILABLE" ? "Geçmiş test sonuçları" : "Değerlendirilebilir senaryo yok"}</h2>
      {report.holdout_start && <p>Doğrulama başlangıcı {dateLabel(report.holdout_start)}. Başvuru maçları bu tarihten önce sabitlendi.</p>}
      <p>{report.excluded} yetersiz veri, {report.unscored_targets_excluded ?? 0} kaynak skoru eksik senaryo değerlendirme dışında.</p>
      {report.excluded_reasons && Object.keys(report.excluded_reasons).length > 0 && <ul className={styles.coverage}>
        {Object.entries(report.excluded_reasons).map(([key, count]) => <li key={key}>
          {key === "AVAILABILITY_UNPROVEN" ? "Maç öncesi erişim kanıtı yetersiz" : "Uygun maç örneklemi yetersiz"} · {count}
        </li>)}
      </ul>}
      {report.status === "INSUFFICIENT_DATA" && <p>Maç öncesi erişimi kanıtlanan örneklem yeterli olduğunda sonuçlar burada görünür.</p>}
      {report.summary && <ul className={styles.coverage}>{Object.entries(report.summary).map(([key, count]) =>
        <li key={key}>{labels[key]} · {count}</li>)}</ul>}
      {report.unavailable_seasons.length > 0 && <p>Okunamayan sezonlar {report.unavailable_seasons.join(", ")}.</p>}
    </section>
    {report.scenarios.map(row => <article key={row.id} className={styles.card}>
      <h3>{row.home} – {row.away}</h3>
      <p className={styles.muted}>{dateLabel(row.date)} · SHA-256 doğrulamalı R2 · Kaynak skoru · {report.rule_version}</p>
      <dl className={styles.lessonFacts}>
        <div><dt>Kuralın değerlendirmesi</dt><dd>{labels[row.expected]}</dd></div>
        <div><dt>Gerçekleşen sonuç</dt><dd>{labels[row.actual]} · {row.score.join("–")}</dd></div>
        <div><dt>Test sonucu</dt><dd>{labels[row.test_result]}</dd></div>
      </dl>
      <p>Form örneklemi ev sahibi {row.sample[0]}, deplasman {row.sample[1]} maç. Puan farkı {number.format(Math.abs(row.points_gap))}.</p>
      {row.test_result === "DIVERGED" && <p>Son beş maçtaki puan farkı bu sonuca yansımadı. Ayrı bir geçmiş testte ev/deplasman örneklemini ve rakip gücünü inceleyin.</p>}
      {row.test_result === "ABSTAINED" && <p>Form farkı kural eşiğini geçmedi. Bu senaryoda yön üretilmedi.</p>}
      <CoverageList rows={row.coverage} />
      {row.evidence_timestamps.length > 0 && <p className={styles.muted}>R2 kanıt zamanı {row.evidence_timestamps.map(t => trTime.format(new Date(t))).join(" · ")}</p>}
    </article>)}
  </div>;
}

export function R2Learning({ lessons = false, initial }: { lessons?: boolean;
  initial?: { league: string; season: string; day?: string; home: string; away: string } }) {
  const [league, setLeague] = useState(initial?.league ?? "de.bl1");
  const [season, setSeason] = useState(initial?.season ?? "2026-2027");
  const [teams, setTeams] = useState<string[]>([]);
  const [fixtures, setFixtures] = useState<Fixture[]>([]);
  const [home, setHome] = useState(initial?.home ?? "");
  const [away, setAway] = useState(initial?.away ?? "");
  const [day, setDay] = useState(() => initial?.day ?? today());
  const [pending, setPending] = useState(false);
  const [catalog, setCatalog] = useState<"loading" | "ready" | "error">("loading");
  const [error, setError] = useState(false);
  const [comparison, setComparison] = useState<Comparison | null>(null);
  const [history, setHistory] = useState<Lessons | null>(null);
  const [request, setRequest] = useState<Record<string, string> | null>(null);

  useEffect(() => {
    if (lessons) return;
    const controller = new AbortController();
    read<{ teams: string[]; fixtures: Fixture[] }>("teams", { league, season }, controller.signal)
      .then(data => {
        if (!controller.signal.aborted) {
          setTeams(data.teams);
          setHome(value => data.teams.includes(value) ? value : "");
          setAway(value => data.teams.includes(value) ? value : "");
          setFixtures(data.fixtures);
          setCatalog("ready");
        }
      })
      .catch(() => { if (!controller.signal.aborted) setCatalog("error"); });
    return () => controller.abort();
  }, [league, season, lessons]);

  useEffect(() => {
    if (!request) return;
    const controller = new AbortController();
    async function run(params: Record<string, string>) {
      try {
        if (lessons) {
          const data = await read<Lessons>("lessons", params, controller.signal);
          if (!controller.signal.aborted) setHistory(data);
        } else {
          const data = await read<Comparison>("compare", params, controller.signal);
          if (!controller.signal.aborted) setComparison(data);
        }
      } catch {
        if (!controller.signal.aborted) setError(true);
      } finally {
        if (!controller.signal.aborted) setPending(false);
      }
    }
    void run(request);
    return () => controller.abort();
  }, [request, lessons]);

  function reset() {
    setRequest(null);
    setPending(false);
    setComparison(null);
    setHistory(null);
    setError(false);
  }

  function changeScope(nextLeague: string, nextSeason: string) {
    reset();
    setCatalog("loading");
    setTeams([]);
    setFixtures([]);
    setHome("");
    setAway("");
    setLeague(nextLeague);
    setSeason(nextSeason);
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    reset();
    setPending(true);
    setRequest(lessons ? { league, season } : { league, season, home, away, day });
  }

  const fixture = fixtures.find(item => item.home_team === home && item.away_team === away && item.date === day);

  return <section className={styles.root} aria-label={lessons ? "R2 eğitim merkezi" : "R2 maç analizi"}>
    <header className={styles.hero}>
      <h1>{lessons ? "Eğitim merkezi" : "Maç analizi"}</h1>
      <p>{lessons
        ? "Kural tabanlı geçmiş değerlendirme. Makine öğrenimi eğitimi yapılmaz."
        : "İki takımı aynı tarih sınırında form, gol dengesi ve saha performansıyla karşılaştırın."}</p>
    </header>
    <form className={styles.card} onSubmit={submit}>
      <div className={styles.controls}>
        <label>Lig<select value={league} onChange={event => changeScope(event.target.value,
          event.target.value === "tr.1" && season === "2026-2027" ? "2025-2026" : season)}>
          {leagues.map(([id, label]) => <option value={id} key={id}>{label}</option>)}
        </select></label>
        <label>Sezon<select value={season} onChange={event => changeScope(league, event.target.value)}>
          {seasons.filter(value => league !== "tr.1" || value !== "2026-2027").map(value => <option key={value}>{value}</option>)}
        </select></label>
        {!lessons && <>
          <label>Arşivdeki fikstür<select value={fixture?.id ?? ""} disabled={catalog !== "ready"} onChange={event => {
            const selected = fixtures.find(item => item.id === event.target.value);
            reset();
            setHome(selected?.home_team ?? "");
            setAway(selected?.away_team ?? "");
            setDay(selected?.date ?? today());
          }}>
            <option value="">Takımları elle seç</option>
            {fixtures.map(item => <option value={item.id} key={item.id}>
              {dateLabel(item.date)} · {item.home_team} – {item.away_team}
            </option>)}
          </select></label>
          <label>Ev sahibi<select required value={home} disabled={catalog !== "ready"} onChange={event => { reset(); setHome(event.target.value); }}>
            <option value="">Takım seçin</option>{teams.map(name => <option key={name}>{name}</option>)}
          </select></label>
          <label>Deplasman<select required value={away} disabled={catalog !== "ready"} onChange={event => { reset(); setAway(event.target.value); }}>
            <option value="">Takım seçin</option>{teams.filter(name => name !== home).map(name => <option key={name}>{name}</option>)}
          </select></label>
          <label>Maç tarihi<input type="date" required value={day} onChange={event => { reset(); setDay(event.target.value); }} /></label>
        </>}
      </div>
      {!lessons && catalog === "loading" && <p role="status">Arşivdeki takımlar okunuyor…</p>}
      {!lessons && catalog === "error" && <p role="alert">Doğrulanmış arşivdeki takımlara ulaşılamadı.</p>}
      <button type="submit" disabled={pending || (!lessons && (!home || !away || home === away || catalog !== "ready"))}>
        {lessons ? "Geçmiş senaryoları değerlendir" : "Takımları karşılaştır"}
      </button>
    </form>
    {pending && <p role="status">R2 arşivi doğrulanıyor…</p>}
    {error && <p role="alert">Doğrulanmış R2 arşivi okunamadı. Daha sonra tekrar deneyin.</p>}
    {comparison && <ComparisonResult report={comparison} />}
    {history && <LessonResults report={history} />}
  </section>;
}
