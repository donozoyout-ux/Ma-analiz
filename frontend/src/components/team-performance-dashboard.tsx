"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { BarChart3, ShieldCheck, Trophy, ShieldAlert, Shield } from "lucide-react";

const LEAGUES = [
  { id: "de.bl1", name: "Bundesliga" },
  { id: "en.pl", name: "Premier League" },
  { id: "es.1", name: "La Liga" },
  { id: "tr.1", name: "Türkiye Süper Lig" },
  { id: "fr.1", name: "Ligue 1" },
  { id: "it.1", name: "Serie A" },
  { id: "be.1", name: "Belçika Pro League" },
] as const;

const SEASONS = ["2024-2025", "2025-2026", "2026-2027", "2027-2028"] as const;

type TeamStats = {
  team: string; league_id: string; season: string; source: string;
  played: number; wins: number; draws: number; losses: number;
  goals_for: number; goals_against: number; goal_difference: number;
  goals_per_match: number | null;
  goals_against_per_match: number | null;
  past_unscored_fixtures: number; future_fixtures: number;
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
    "clean_sheets", "matches_analyzed", "past_unscored_fixtures", "future_fixtures"];
  return typeof data.team === "string" && typeof data.league_id === "string" &&
    typeof data.season === "string" && typeof data.source === "string" &&
    counts.every(key => typeof data[key] === "number" && Number.isSafeInteger(data[key]) && (data[key] as number) >= 0) &&
    typeof data.goal_difference === "number" && Number.isSafeInteger(data.goal_difference) &&
    (data.goals_per_match === null || typeof data.goals_per_match === "number") &&
    (data.goals_against_per_match === null || typeof data.goals_against_per_match === "number") &&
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

  const [teams, setTeams] = useState<string[]>([]);
  const blocked = league === "tr.1" && season >= "2026-2027";
  const waiting = season === "2027-2028";
  useEffect(() => {
    if (blocked || waiting) return;
    const controller = new AbortController();
    const params = new URLSearchParams({ league, season });
    fetch(`/api/v1/analysis/r2/teams?${params}`, { signal: controller.signal, cache: "no-store" })
      .then(async response => {
        if (!response.ok) throw new Error("TEAM_CATALOG_UNAVAILABLE");
        const value: { teams?: unknown } = await response.json();
        if (!Array.isArray(value.teams) || !value.teams.every(name => typeof name === "string"))
          throw new Error("INVALID_TEAM_CATALOG");
        if (!controller.signal.aborted) setTeams(value.teams);
      })
      .catch(() => { if (!controller.signal.aborted) setError(true); });
    return () => controller.abort();
  }, [league, season, blocked, waiting]);

  const resetScope = (nextLeague: string, nextSeason: string) => {
    setLeague(nextLeague);
    setSeason(nextSeason);
    setTeam("");
    setTeams([]);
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

  const winRate = data ? percent(data.wins, data.played) : 0;
  const drawRate = data ? percent(data.draws, data.played) : 0;
  const lossRate = data ? percent(data.losses, data.played) : 0;

  const strengths: string[] = [];
  const weaknesses: string[] = [];
  if (data && data.played > 0) {
    const winRateVal = data.wins / data.played;
    const cleanSheetRateVal = data.clean_sheets / data.played;
    const homeWinRateVal = data.home_played > 0 ? data.home_wins / data.home_played : 0;
    if (winRateVal > 0.5) strengths.push("Yüksek galibiyet oranı");
    if (cleanSheetRateVal > 0.3) strengths.push("Yüksek gol yemeden bitirme oranı");
    if (data.goals_per_match && data.goals_per_match > 1.5) strengths.push("Yüksek gol ortalaması");
    if (homeWinRateVal > 0.5) strengths.push("Ev sahibi olarak güçlü");
    if (data.losses > data.wins) weaknesses.push("Mağlubiyet oranı galibiyetinden yüksek");
    if (data.clean_sheets === 0 && data.played > 0) weaknesses.push("Gol yemeden bitirilen maç yok");
    if (data.goals_against > data.goals_for) weaknesses.push("Yenilen gol atılan golden fazla");
    if (strengths.length === 0) strengths.push("Belirgin güçlü yön tespit edilmedi");
    if (weaknesses.length === 0) weaknesses.push("Belirgin zayıf yön tespit edilmedi");
  }

  return (
    <section className="team-performance-dashboard" aria-label="Takım performansı paneli">
      <header className="topbar">
        <div className="topbar-main">
          <span className="eyebrow"><BarChart3 size={16} aria-hidden="true"/> MAÇ ANALİSTİ / TAKIM PERFORMANSI</span>
          <h1 className="title">Takım performansı <span>veriyle.</span></h1>
          <p className="page-intro">Lig, sezon ve tam takım adıyla doğrulanmış R2 arşivinden takım istatistiklerini analiz et. Yalnız kaynakta maç sonu skoru bulunan maçlar hesaplanmaya dahil edilir.</p>
          <span className="hero-note"><ShieldCheck size={16} aria-hidden="true"/> R2 salt okunur · SQL kullanılmaz · oran tahmini üretilmez</span>
        </div>
      </header>

      <nav className="team-analysis-links" aria-label="R2 analiz görünümleri">
        <Link href="/analysis">Maç karşılaştırması</Link>
        <Link href="/analysis?tab=lessons">Eğitim merkezi</Link>
      </nav>
      <div>
        <form className="filter-strip" onSubmit={event => {
          event.preventDefault();
          if (team) { setQuery(team); setRetry(value => value + 1); }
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
          <label><span>Takım</span>
            <select value={team} disabled={blocked || waiting || !teams.length}
              onChange={event => setTeam(event.target.value)}>
              <option value="">Takım seçin</option>
              {teams.map(name => <option key={name}>{name}</option>)}
            </select>
          </label>
          <button className="primary-button" type="submit" disabled={!team}>
            Analiz et
          </button>
        </form>
      </div>

      {blocked || waiting ? (
        <div className="card empty" role="status">{blocked ? "Bu sezon için lisanslı kaynak bulunmuyor." : "Sezon için onaylı kaynak bekleniyor."}</div>
      ) : error ? (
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
          <span>{(data.warnings.includes("NO_SOURCE_SCORES_IN_ARCHIVE") ? "Kaynakta maç sonu skoru yok." : "") || `${leagueName} {season} için doğrulanmış R2 kaydı bulunamadı.`}</span>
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
            <span className="sample-badge">{data.played} skorlu maç</span>
          </div>

          <p className="scope-note">Atılan / yenen gol ortalaması {data.goals_per_match?.toFixed(2)} / {data.goals_against_per_match?.toFixed(2)} · Gelecek fikstür {data.future_fixtures}</p>
          <div className="kpi-grid" role="group" aria-label="Takımın gerçek sonuç istatistikleri">
            {[
              ["Oynanan maç", data.played],
              ["Galibiyet", data.wins],
              ["Beraberlik", data.draws],
              ["Mağlubiyet", data.losses],
              ["Galibiyet oranı", `${winRate}%`],
              ["Beraberlik oranı", `${drawRate}%`],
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
              <p className="scope-note">G/B/M, arşivdeki kaynak maç sonu skorlarından hesaplanır.</p>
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

            <section className="card panel" aria-labelledby="strengths-weaknesses">
              <div className="panel-head"><h3 id="strengths-weaknesses">Güçlü ve zayıf yönler</h3><span>R2 veri kapsamına dayalı değerlendirme</span></div>
              <div className="strength-weakness-grid">
                <div className="strength-card card">
                  <h4><Shield size={18} aria-hidden="true"/> Güçlü yönler</h4>
                  <ul>{strengths.map((s, i) => <li key={i}>{s}</li>)}</ul>
                </div>
                <div className="weakness-card card">
                  <h4><ShieldAlert size={18} aria-hidden="true"/> Zayıf yönler</h4>
                  <ul>{weaknesses.map((s, i) => <li key={i}>{s}</li>)}</ul>
                </div>
              </div>
              <p className="scope-note">Bu değerlendirme yalnızca doğrulanmış R2 arşivindeki maç sonuçlarına dayanır; tahmin veya garanti değildir.</p>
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
                <ul>{data.warnings.map((message, index) => <li key={index}>{message === "PAST_FIXTURES_WITHOUT_SCORE" ? `${data.past_unscored_fixtures} geçmiş fikstürün kaynak skoru yok.` : message}</li>)}</ul>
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
