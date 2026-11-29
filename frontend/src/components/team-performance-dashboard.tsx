"use client";

import { useEffect, useState } from "react";
import { BarChart3, ShieldCheck, Trophy, Home, ArrowLeft, Shell, ShieldAlert } from "lucide-react";

const LEAGUES = [
  { id: "de.bl1", name: "Bundesliga" },
  { id: "en.pl", name: "Premier League" },
  { id: "es.1", name: "La Liga" },
  { id: "tr.1", name: "Türkiye Süper Lig" },
] as const;

const SEASONS = ["2024-2025", "2025-2026", "2026-2027", "2027-2028"] as const;

type TeamStats = {
  team: string; league_id: string; season: string; source: string;
  played: number; wins: number; draws: number; losses: number;
  goals_for: number; goals_against: number; goal_difference: number;
  goals_per_match: number | null;
  clean_sheets: number; clean_sheet_rate: number | null;
  home_played: number; home_wins: number; home_goals_for: number; home_goals_against: number;
  away_played: number; away_wins: number; away_goals_for: number; away_goals_against: number;
  form_5: string[]; form_10: string[];
  matches_analyzed: number; warnings: string[]; operation: string;
};

type ApiResponse = TeamStats;

function validStats(value: unknown): value is TeamStats {
  if (!value || typeof value !== "object" || Array.isArray(value)) return false;
  const data = value as Record<string, unknown>;
  const counts = ["played", "wins", "draws", "losses", "goals_for", "goals_against",
    "home_played", "home_wins", "home_goals_for", "home_goals_against",
    "away_played", "away_wins", "away_goals_for", "away_goals_against",
    "clean_sheets", "matches_analyzed"];
  return typeof data.team === "string" && typeof data.league_id === "string" &&
    typeof data.season === "string" && typeof data.source === "string" &&
    counts.every(key => typeof data[key] === "number" && Number.isSafeInteger(data[key]) && (data[key] as number) >= 0) &&
    typeof data.goal_difference === "number" && Number.isSafeInteger(data.goal_difference) &&
    (data.goals_per_match === null || typeof data.goals_per_match === "number") &&
    (data.clean_sheet_rate === null || typeof data.clean_sheet_rate === "number") &&
    Array.isArray(data.form_5) && data.form_5.every(item => typeof item === "string") &&
    Array.isArray(data.form_10) && data.form_10.every(item => typeof item === "string") &&
    Array.isArray(data.warnings) && data.warnings.every(item => typeof item === "string");
}

function percent(part: number, total: number): number {
  return total > 0 ? Math.round((part / total) * 100) : 0;
}

function resultLabel(value: string): string {
  return { W: "G", D: "B", L: "M" }[value.toUpperCase()] ?? "?";
}

function resultMeaning(value: string): string {
  return { W: "Galibiyet", D: "Beraberlik", L: "Mağlubiyet" }[value.toUpperCase()] ?? "Bilinmiyor";
}

export function TeamPerformanceDashboard() {
  const [league, setLeague] = useState("de.bl1");
  const [season, setSeason] = useState("2026-2027");
  const [team, setTeam] = useState("");
  const [query, setQuery] = useState("");
  const [data, setData] = useState<TeamStats | null>(null);
  const [error, setError] = useState(false);
  const [retry, setRetry] = useState(0);
  const leagueName = LEAGUES.find(x => x.id === league)?.name ?? "Bilinmeyen lig";

  const resetScope = (nextLeague: string, nextSeason: string) => {
    setLeague(nextLeague);
    setSeason(nextSeason);
    setTeam("");
    setQuery("");
    setData(null);
    setError(false);
  };

  useEffect(() => {
    const controller = new AbortController();
    setData(null);
    setError(false);
    if (!query.trim()) return () => controller.abort();
    const params = new URLSearchParams({ league, season, team: query });
    fetch(`/api/v1/team-performance-r2?${params.toString()}`, {
      signal: controller.signal, cache: "no-store",
    })
      .then(async response => {
        if (!response.ok) throw new Error("TEAM_STATS_UNAVAILABLE");
        const value: unknown = await response.json();
        if (!validStats(value) || value.league_id !== league ||
            value.season !== season || value.team !== query) {
          throw new Error("INVALID_TEAM_STATS_RESPONSE");
        }
        return value as TeamStats;
      })
      .then(value => { if (!controller.signal.aborted) setData(value); })
      .catch(e => { if (!controller.signal.aborted && e.name !== "AbortError") setError(true); });
    return () => controller.abort();
  }, [league, season, query, retry]);

  const recent5 = data?.form_5 ?? [];
  const recent10 = data?.form_10 ?? [];
  const hasData = data && data.played > 0;

  return (
    <section className="team-performance-dashboard" aria-label="Takım performansı paneli">
      <header className="topbar">
        <div className="topbar-main">
          <span className="eyebrow"><BarChart3 size={16} aria-hidden="true"/> MA-ANALİZ / TAKIM PERFORMANSI</span>
          <h1 className="title">Takım performansı <span>veriyle.</span></h1>
          <p className="page-intro">Lig, sezon ve tam takım adıyla doğrulanmış R2 arşivinden takım istatistiklerini analiz et. Yalnız kaynakta maç sonu skoru bulunan maçlar hesaplanmaya dahil edilir.</p>
          <span className="hero-note"><ShieldCheck size={16} aria-hidden="true"/> R2 salt okunur · SQL kullanılmaz · oran tahmini üretilmez</span>
        </div>
      </header>

      <div className="filter-strip">
        <form onSubmit={event => {
          event.preventDefault();
          if (team.trim()) setQuery(team.trim());
        }}>
          <label><span>Lig</span>
            <select aria-label="Analiz ligi" value={league}
              onChange={event => resetScope(event.target.value, season)}>
              {LEAGUES.map(x => <option key={x.id} value={x.id}>{x.name}</option>)}
            </select>
          </label>
          <label><span>Sezon</span>
            <select aria-label="Analiz sezonu" value={season}
              onChange={event => resetScope(league, event.target.value)}>
              {SEASONS.map(x => <option key={x} value={x}>{x.replace("-", "/")}</option>)}
            </select>
          </label>
          <label><span>Takım adı (kayıttaki tam isim)</span>
            <input id="team-performance-team" value={team} maxLength={150}
              onChange={event => setTeam(event.target.value)}
              placeholder="Örn. FC Bayern München" />
          </label>
          <button className="primary-button" type="submit" disabled={!team.trim()}>
            Analiz et
          </button>
          <button className="quiet-button" type="button" onClick={() => setRetry(n => n + 1)} disabled={!team.trim()}>
            Yeniden dene
          </button>
        </form>
      </div>

      {error ? (
        <div className="card empty" role="alert">
          <div><ShieldAlert size={20} aria-hidden="true"/><strong>Takım istatistikleri okunamadı</strong></div>
          <span>R2 arşivi veya API yanıtı doğrulanamadı; hesaplama yapılmadı.</span>
        </div>
      ) : data === null ? (
        <div className="card empty" role="status">
          {query ? "Takımın doğrulanabilir maç sonuçları yükleniyor…" : "Lig, sezon ve tam takım adını seçerek analize başlayın."}
        </div>
      ) : !hasData ? (
        <div className="card empty">
          <div><Trophy size={20} aria-hidden="true"/><strong>Bu takım için doğrulanmış sonuç yok</strong></div>
          <span>{data.warnings.join(" · ") || `${leagueName} {season} için doğrulanmış R2 kaydı bulunamadı.`}</span>
          <p className="scope-note">Skoru olmayan gelecek fikstürler tamamlanmış maç olarak sayılmaz. Eksik veri 0 olarak uydurulmaz.</p>
        </div>
      ) : (
        <>
          <div className="team-bar card">
            <div>
              <span className="kicker">SEÇİLİ TAKIM</span>
              <h2>{data.team}</h2>
              <p>{data.league_id} · {data.season.replace("-", "/")} · örneklem: {data.played} maç</p>
            </div>
            <span className="sample-badge">n = {data.played}</span>
          </div>

          <div className="kpi-grid" role="group" aria-label="Takımın gerçek sonuç istatistikleri">
            {[
              ["Oynanan maç", data.played],
              ["Galibiyet", data.wins],
              ["Beraberlik", data.draws],
              ["Mağlubiyet", data.losses],
              ["Atılan gol", data.goals_for],
              ["Yenilen gol", data.goals_against],
              ["Gol averajı", data.goal_difference],
              ["Maç başına gol", data.goals_per_match === null ? "—" : data.goals_per_match.toFixed(2)],
              ["Gol yemeden maç", data.clean_sheets],
              ["Gol yemeden oran", data.clean_sheet_rate === null ? "—" : `%${(data.clean_sheet_rate * 100).toFixed(1)}`],
            ].map(([label, value]) => (
              <div className="kpi-card card" key={label}>
                <span className="kpi-label">{label}</span>
                <strong className="kpi-value">{value}</strong>
              </div>
            ))}
          </div>

          <div className="analysis-panels">
            <section className="card panel" aria-labelledby="result-distribution">
              <div className="panel-head"><h3 id="result-distribution">Sonuç dağılımı</h3><span>{data.played} maç</span></div>
              <div className="outcome-track" role="img" aria-label={`${data.wins} galibiyet, ${data.draws} beraberlik, ${data.losses} mağlubiyet`}>
                <span className="result-win" style={{ width: `${percent(data.wins, data.played)}%` }} />
                <span className="result-draw" style={{ width: `${percent(data.draws, data.played)}%` }} />
                <span className="result-loss" style={{ width: `${percent(data.losses, data.played)}%` }} />
              </div>
              <div className="outcome-legend">
                <span><i className="result-win"/> G {data.wins}</span>
                <span><i className="result-draw"/> B {data.draws}</span>
                <span><i className="result-loss"/> M {data.losses}</span>
              </div>
              <p className="scope-note">G/B/M yalnız doğrulanmış maçların nihai sonuçlarıdır.</p>
            </section>

            <section className="card panel" aria-labelledby="home-away">
              <div className="panel-head"><h3 id="home-away">İç saha / deplasman</h3><span>Maç ve galibiyet</span></div>
              <div className="split-rows">
                <div className="split-row">
                  <div><strong>İç saha</strong><span>{data.home_played} maç · {data.home_wins} galibiyet</span></div>
                  <div className="mini-track" role="img" aria-label={`İç saha: ${data.home_played} maç, ${data.home_wins} galibiyet`}>
                    <span style={{ width: `${percent(data.home_wins, data.home_played)}%` }} />
                  </div>
                </div>
                <div className="split-row">
                  <div><strong>Deplasman</strong><span>{data.away_played} maç · {data.away_wins} galibiyet</span></div>
                  <div className="mini-track" role="img" aria-label={`Deplasman: ${data.away_played} maç, ${data.away_wins} galibiyet`}>
                    <span style={{ width: `${percent(data.away_wins, data.away_played)}%` }} />
                  </div>
                </div>
              </div>
              <p className="scope-note">Bir takım için maç sayısı sıfırsa yüzde veya başarı iddiası üretilmez.</p>
            </section>
          </div>

          <section className="card panel" aria-labelledby="recent-form">
            <div className="panel-head"><h3 id="recent-form">Son maç formu</h3><span>Yeniden eskiye · en fazla 10 maç</span></div>
            <div className="form-rows">
              <div className="form-column">
                <strong>Son 5 maç</strong>
                <ol className="form-list" aria-label="Son 5 maç">
                  {recent5.length ? recent5.map((item, index) => (
                    <li key={index} className={`form-result form-${["W", "D", "L"].includes(item.toUpperCase()) ? item.toLowerCase() : "unknown"}`}
                      title={resultMeaning(item)} aria-label={`${index + 1}. maç: ${resultMeaning(item)}`}>
                      {resultLabel(item)}
                    </li>
                  )) : <li className="form-empty">Veri yok</li>}
                </ol>
              </div>
              <div className="form-column">
                <strong>Son 10 maç</strong>
                <ol className="form-list" aria-label="Son 10 maç">
                  {recent10.length ? recent10.map((item, index) => (
                    <li key={index} className={`form-result form-${["W", "D", "L"].includes(item.toUpperCase()) ? item.toLowerCase() : "unknown"}`}
                      title={resultMeaning(item)} aria-label={`${index + 1}. maç: ${resultMeaning(item)}`}>
                      {resultLabel(item)}
                    </li>
                  )) : <li className="form-empty">Veri yok</li>}
                </ol>
              </div>
            </div>
            {data.warnings.length > 0 && (
              <div className="warnings" role="status">
                <strong>Veri kapsamı uyarıları</strong>
                <ul>{data.warnings.map((message, index) => <li key={index}>{message}</li>)}</ul>
              </div>
            )}
          </section>

          <p className="scope-note">
            Kaynak: doğrulanmış R2 arşivleri (OpenFootball · CC0). Skorlar kaynak tarafından bildirildi; bağımsız doğrulama yapılmadı.
            Oran verisi bulunmuyorsa oran tahmini üretilmez. Eksik veri 0 olarak uydurulmaz.
          </p>
        </>
      )}
    </section>
  );
}
