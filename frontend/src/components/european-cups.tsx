"use client";

import { useEffect, useState } from "react";
import { CalendarDays, RefreshCw } from "lucide-react";
import { formatMatchTime, istanbulDay, statusLabel } from "@/lib/matches";

type Cup = { slug: string; name: string; league_id: string; shortcut: string; season: string };
type CupMatch = { provider_match_id: string; league_id: string; home_team: string; away_team: string;
  start_time: string; status: string; score: [number, number] | null };
type Catalog = { competitions: Cup[]; odds_available: boolean; attribution: string };
type DayResponse = { matches: CupMatch[]; league_name: string; attribution: string; odds_available: boolean };
type TeamMetric = { status?: string; sample_size?: number; average?: number | null };
type TeamWindow = { matches: number; required_matches: number; status: string; wins?: number; draws?: number; losses?: number;
  goals_for?: number; goals_against?: number };
type TeamTechWindow = { corners_for?: TeamMetric; corners_against?: TeamMetric; yellow_cards?: TeamMetric; red_cards?: TeamMetric };
type EuropeanTeamReport = {
  resolved_team: string; scope: "all" | "domestic" | "european";
  domestic_matches: number; european_matches: number; european_history_status: string;
  leagues_used: string[]; status: string;
  windows?: Record<string, TeamWindow>;
  technical_windows?: Record<string, TeamTechWindow>;
};

const FALLBACK_CUPS: Cup[] = [
  { slug: "bundesliga", name: "Bundesliga", league_id: "de.bl1", shortcut: "bl1", season: "2026-2027" },
  { slug: "champions-league", name: "UEFA Champions League", league_id: "uefa.cl", shortcut: "ucl", season: "2026-2027" },
  { slug: "europa-league", name: "UEFA Europa League", league_id: "uefa.el", shortcut: "uel2026", season: "2026-2027" },
  { slug: "conference-league", name: "UEFA Conference League", league_id: "uefa.ecl", shortcut: "uecl2026", season: "2026-2027" },
];

export function EuropeanCups() {
  const [cups, setCups] = useState(FALLBACK_CUPS);
  const [slug, setSlug] = useState("bundesliga");
  const [day, setDay] = useState(() => istanbulDay(new Date()));
  const [rows, setRows] = useState<CupMatch[] | null>(null);
  const [error, setError] = useState("");
  const [refresh, setRefresh] = useState(0);
  const [selectedMatch, setSelectedMatch] = useState<CupMatch | null>(null);
  const [analysisScope, setAnalysisScope] = useState<"all" | "domestic" | "european">("all");
  const [analysisLast, setAnalysisLast] = useState<5 | 10 | 20>(10);
  const [teamReports, setTeamReports] = useState<[EuropeanTeamReport, EuropeanTeamReport] | null>(null);
  const [analysisLoading, setAnalysisLoading] = useState(false);
  const [analysisError, setAnalysisError] = useState("");

  useEffect(() => {
    const controller = new AbortController();
    fetch("/api/v1/competitions/europe", { signal: controller.signal })
      .then(response => response.ok ? response.json() as Promise<Catalog> : Promise.reject())
      .then(value => {
        if (Array.isArray(value.competitions) && value.competitions.length === 3) setCups([FALLBACK_CUPS[0], ...value.competitions]);
      })
      .catch(() => {});
    return () => controller.abort();
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    setRows(null); setError("");
    const apiPath = slug === "bundesliga" ? "competitions/bundesliga/matches" : `competitions/europe/${slug}/matches`;
    fetch(`/api/v1/${apiPath}?day=${encodeURIComponent(day)}`,
      { signal: controller.signal, cache: "no-store" })
      .then(async response => {
        if (response.status === 429) throw new Error("Kaynak çağrı sınırı doldu. Bir dakika sonra tekrar deneyebilirsin.");
        if (!response.ok) throw new Error("Turnuva verisine ulaşılamadı. Lütfen daha sonra tekrar dene.");
        return response.json() as Promise<DayResponse>;
      })
      .then(value => {
        if (!Array.isArray(value.matches) || value.matches.length > 150
          || value.matches.some(row => row.league_id !== cups.find(c => c.slug === slug)?.league_id)) {
          throw new Error("Kaynak verisi doğrulanamadı.");
        }
        if (!controller.signal.aborted) setRows(value.matches);
      })
      .catch(reason => { if (!controller.signal.aborted) setError(reason instanceof Error ? reason.message : "Veri alınamadı."); });
    return () => controller.abort();
  }, [slug, day, refresh]); // use only the currently selected competition, never mix sources

  useEffect(() => {
    if (!selectedMatch) {
      setTeamReports(null);
      setAnalysisError("");
      return;
    }
    const controller = new AbortController();
    setAnalysisLoading(true);
    setAnalysisError("");
    const loadTeam = (team: string) =>
      fetch(`/api/v1/competitions/europe/team-analysis?team=${encodeURIComponent(team)}&scope=${analysisScope}&last=${analysisLast}`,
        { signal: controller.signal, cache: "no-store" })
        .then(async r => {
          if (!r.ok) throw new Error("Takım analizi alınamadı.");
          return r.json() as Promise<EuropeanTeamReport>;
        });
    Promise.all([loadTeam(selectedMatch.home_team), loadTeam(selectedMatch.away_team)])
      .then(([homeRep, awayRep]) => {
        if (!controller.signal.aborted) setTeamReports([homeRep, awayRep]);
      })
      .catch(err => {
        if (!controller.signal.aborted) setAnalysisError(err instanceof Error ? err.message : "Analiz yüklenemedi.");
      })
      .finally(() => {
        if (!controller.signal.aborted) setAnalysisLoading(false);
      });
    return () => controller.abort();
  }, [selectedMatch, analysisScope, analysisLast]);

  return <div className="explorer-stack">
    <div className="card filter-panel">
      <div className="filter-heading"><span><CalendarDays size={17} /> Bundesliga ve Avrupa kupaları</span><span>2026–2027</span></div>
      <div className="filter-grid center-filter-grid">
        <label><span>Turnuva</span>
          <select aria-label="Avrupa turnuvası" value={slug} onChange={e => setSlug(e.target.value)}>
            {cups.map(cup => <option key={cup.slug} value={cup.slug}>{cup.name}</option>)}
          </select>
        </label>
        <label><span>Tarih · Türkiye saati</span>
          <input type="date" aria-label="Maç tarihi" min="2026-07-01" max="2027-06-30" value={day} onChange={e => setDay(e.target.value)} />
        </label>
        <button className="quiet-button center-submit" type="button" onClick={() => setRefresh(n => n + 1)}>
          <RefreshCw size={16} /> Yenile
        </button>
      </div>
    </div>
    <section className="card match-list-panel" aria-live="polite" aria-busy={!rows && !error}>
      <div className="list-toolbar"><div>
        <strong>{cups.find(c => c.slug === slug)?.name ?? "Avrupa turnuvası"}</strong>
        <span>{rows ? `${rows.length} maç bulundu` : "Veriler kontrol ediliyor"}</span>
      </div></div>
      {error ? <div className="empty" role="alert"><strong>{error}</strong></div>
      : !rows ? <div className="center-loading" role="status">OpenLigaDB maçları yükleniyor…</div>
      : rows.length === 0 ? <div className="empty"><CalendarDays size={28}/><strong>Bu tarihte kayıtlı maç bulunamadı</strong><span>Başka bir tarih deneyebilirsin.</span></div>
      : <div className="records-scroll" role="region" tabIndex={0} aria-label="Avrupa kupası maçları">
          <table className="records-table"><thead><tr><th>Tarih · TSİ</th><th>Maç</th><th>Durum</th><th>Kaynak skoru</th><th>Analiz</th></tr></thead>
            <tbody>{rows.map(match => <tr key={match.provider_match_id}>
              <td>{formatMatchTime(match.start_time)}</td>
              <td>{match.home_team} – {match.away_team}</td>
              <td>{statusLabel(match.status)}</td>
              <td>{match.score ? `${match.score[0]} – ${match.score[1]}` : "Henüz yok"}</td>
              <td><button type="button" className="quiet-button" onClick={() => setSelectedMatch(match)}>Takım Geçmişi</button></td>
            </tr>)}</tbody>
          </table>
        </div>}
    </section>
    {selectedMatch && <section className="card match-list-panel" aria-live="polite">
      <div className="list-toolbar">
        <div>
          <strong>{selectedMatch.home_team} – {selectedMatch.away_team}</strong>
          <span>Ortak takım analiz motoru (yerel lig + UEFA kapsamı)</span>
        </div>
        <div className="filter-grid">
          <label><span>Kapsam</span>
            <select aria-label="Turnuva kapsamı" value={analysisScope} onChange={e => setAnalysisScope(e.target.value as "all" | "domestic" | "european")}>
              <option value="all">Tüm turnuvalar</option>
              <option value="domestic">Yerel lig</option>
              <option value="european">Avrupa kupaları</option>
            </select>
          </label>
          <label><span>Örneklem</span>
            <select aria-label="Maç penceresi" value={analysisLast} onChange={e => setAnalysisLast(Number(e.target.value) as 5 | 10 | 20)}>
              <option value={5}>Son 5 maç</option>
              <option value={10}>Son 10 maç</option>
              <option value={20}>Son 20 maç</option>
            </select>
          </label>
        </div>
      </div>
      {analysisLoading ? <p className="center-loading" role="status">Takım geçmişi hesaplanıyor…</p>
      : analysisError ? <p className="empty" role="alert">{analysisError}</p>
      : teamReports && <div className="filter-grid">
        {teamReports.map(rep => {
          const w = rep.windows?.[String(analysisLast)];
          const tw = rep.technical_windows?.[String(analysisLast)];
          const fmt = (m?: TeamMetric) => m?.sample_size && m.average !== null && m.average !== undefined ? `${m.average} (n=${m.sample_size})` : "Veri yok";
          return <article key={rep.resolved_team} className="card">
            <h3>{rep.resolved_team}</h3>
            <p className="scope-note">
              Yerel lig: {rep.domestic_matches} maç · UEFA: {rep.european_matches} maç ({rep.european_history_status === "AVAILABLE" ? "UEFA mevcut" : "UEFA geçmişi mevcut değil"})
            </p>
            {w ? <p>
              Son {analysisLast}: {w.matches}/{w.required_matches} ({w.status})
              {w.wins !== undefined ? ` · ${w.wins}G ${w.draws}B ${w.losses}M · Gol ${w.goals_for}/${w.goals_against}` : ""}
            </p> : <p>Pencere verisi yok</p>}
            {tw && <p className="scope-note">
              Korner: {fmt(tw.corners_for)} · Sarı kart: {fmt(tw.yellow_cards)} · Kırmızı kart: {fmt(tw.red_cards)}
            </p>}
          </article>;
        })}
      </div>}
    </section>}
    <p className="scope-note">Veri: OpenLigaDB · ODbL 1.0. Skorlar tek kaynak gözlemidir, bağımsız doğrulama değildir. Oran verisi bu kaynakta yoktur. Bu ekran henüz PostgreSQL/R2 arşivi değil, salt okunur kaynak görünümüdür.</p>
  </div>;
}
