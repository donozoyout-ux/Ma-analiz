"use client";

import { useEffect, useState } from "react";

const LEAGUES = [{id:"de.bl1",name:"Bundesliga"},{id:"en.pl",name:"Premier League"},{id:"es.ll",name:"La Liga"}] as const;
const SEASONS = ["2024-2025","2025-2026","2026-2027"] as const;

type Stats = {
  league_id: string; season: string;
  team: string; played: number; wins: number; draws: number; losses: number;
  goals_for: number; goals_against: number; goal_difference: number;
  home_played: number; home_wins: number; away_played: number; away_wins: number;
  form: string[]; warnings: string[];
};

function validStats(value: unknown): value is Stats {
  if (!value || typeof value !== "object" || Array.isArray(value)) return false;
  const data = value as Record<string, unknown>;
  const counts = ["played", "wins", "draws", "losses", "goals_for", "goals_against", "home_played", "home_wins", "away_played", "away_wins"];
  return typeof data.league_id === "string" && typeof data.season === "string" &&
    typeof data.team === "string" && data.team.trim().length > 0 &&
    counts.every(key => typeof data[key] === "number" && Number.isSafeInteger(data[key]) && (data[key] as number) >= 0) &&
    typeof data.goal_difference === "number" && Number.isSafeInteger(data.goal_difference) &&
    Array.isArray(data.form) && data.form.every(item => typeof item === "string") &&
    Array.isArray(data.warnings) && data.warnings.every(item => typeof item === "string");
}

export function BundesligaTeamPerformance({ strictResponse = false, enhanced = false }: { strictResponse?: boolean; enhanced?: boolean }) {
  const [league, setLeague] = useState("de.bl1");
  const [season, setSeason] = useState("2026-2027");
  const [team, setTeam] = useState("FC Bayern München");
  const [query, setQuery] = useState("FC Bayern München");
  const [data, setData] = useState<Stats | null>(null);
  const [error, setError] = useState(false);
  const [retry, setRetry] = useState(0);
  const leagueName = LEAGUES.find(x=>x.id===league)?.name ?? "Bilinmeyen lig";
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
    const params = new URLSearchParams({league, season, team:query});
    fetch("/api/v1/league/performance/team-performance?" + params.toString(), {
      signal: controller.signal, cache:"no-store",
    })
      .then(async response => {
        if (!response.ok) throw new Error("TEAM_STATS_UNAVAILABLE");
        const value: unknown = await response.json();
        if (!validStats(value) || value.league_id !== league ||
            value.season !== season || value.team !== query ||
            value.wins + value.draws + value.losses !== value.played) {
          throw new Error("INVALID_TEAM_STATS_RESPONSE");
        }
        return value as Stats;
      })
      .then(value => { if (!controller.signal.aborted) setData(value); })
      .catch(e => { if (!controller.signal.aborted && e.name !== "AbortError") setError(true); });
    return () => controller.abort();
  }, [league, season, query, retry]);


  // The Stitch view is a data-first team analysis surface. Production uses the
  // original section until the design is reviewed and explicitly accepted.
  if (enhanced) {
    const percent = (part: number, total: number) => total > 0 ? Math.max(0, Math.min(100, (part / total) * 100)) : 0;
    const formLabel = (value: string) => ({ W: "G", D: "B", L: "M" } as Record<string, string>)[value.toUpperCase()] ?? "?";
    const formMeaning = (value: string) => ({ W: "Galibiyet", D: "Beraberlik", L: "Mağlubiyet" } as Record<string, string>)[value.toUpperCase()] ?? "Durum bilinmiyor";
    return <section className="stitch-team-analysis" aria-labelledby="stitch-team-heading" aria-busy={!error && !!query && data === null}>
      <div className="stitch-analysis-heading">
        <div><span className="section-kicker">VERİSEL ANALİZ / TAKIM PERFORMANSI</span>
          <h2 id="stitch-team-heading">Takım performansını incele</h2>
          <p>Üç lig, üç sezon · yalnız doğrulanmış SQL sonuçları; oranlardan bağımsız.</p>
        </div>
        <span className="stitch-analysis-scope">{leagueName} · {season.replace("-", "/")}</span>
      </div>
      <form className="card stitch-team-filter" onSubmit={event => {
        event.preventDefault();
        if (team.trim()) setQuery(team.trim());
      }}>
        <label htmlFor="analysis-league">Lig</label>
        <select id="analysis-league" aria-label="Analiz ligi" value={league}
          onChange={event => resetScope(event.target.value, season)}>
          {LEAGUES.map(x=><option key={x.id} value={x.id}>{x.name}</option>)}
        </select>
        <label htmlFor="analysis-season">Sezon</label>
        <select id="analysis-season" aria-label="Analiz sezonu" value={season}
          onChange={event => resetScope(league, event.target.value)}>
          {SEASONS.map(x=><option key={x} value={x}>{x}</option>)}
        </select>
        <label htmlFor="bundesliga-team">Takım adı (kayıttaki tam isim)</label>
        <input id="bundesliga-team" value={team} maxLength={150}
          onChange={event => setTeam(event.target.value)} placeholder="Örn. FC Bayern München" />
        <button className="primary-button" type="submit" disabled={!team.trim()}>Analiz et</button>
        <span className="stitch-team-filter-hint">Tam takım adını yazın. Lig/sezon değişince takım sıfırlanır. Yalnız SQL; R2 tarihsel arşivi dahil değildir.</span>
      </form>
      {error ? <div className="card empty" role="alert">
        <strong>Takım istatistikleri okunamadı</strong>
        <span>Veritabanı veya API yanıtı doğrulanamadı; hesaplama yapılmadı.</span>
        <button className="quiet-button" onClick={() => setRetry(n => n + 1)}>Yeniden dene</button>
      </div> : data === null ? <div className="card empty" role="status">
        {query ? "Takımın doğrulanabilir maç sonuçları yükleniyor…" : "Lig, sezon ve tam takım adını seçerek analize başlayın."}
      </div> : data.played === 0 ? <div className="card empty">
        <strong>Bu takım için doğrulanmış sonuç yok</strong>
        <span>{leagueName} {season} için doğrulanmış SQL sonucu bulunamadı. Tam kayıt adını kontrol edin.</span>
      </div> : <>
        <div className="stitch-analysis-team-bar card">
          <div><span className="section-kicker">SEÇİLİ TAKIM</span><h3>{data.team}</h3>
            <p>Örneklem: {data.played} maç · yalnız API tarafından döndürülen sonuçlar</p>
          </div>
          <span className="stitch-analysis-sample">n = {data.played}</span>
        </div>
        <div className="stitch-analysis-kpis" role="group" aria-label="Takımın gerçek sonuç istatistikleri">
          {[
            ["Oynanan maç", data.played], ["Galibiyet", data.wins],
            ["Beraberlik", data.draws], ["Mağlubiyet", data.losses],
            ["Atılan gol", data.goals_for], ["Yenilen gol", data.goals_against],
            ["Gol averajı", data.goal_difference],
          ].map(([label, value]) => <div className="card stitch-analysis-kpi" key={label}>
            <span>{label}</span><strong>{value}</strong>
          </div>)}
        </div>
        <div className="stitch-analysis-panels">
          <section className="card stitch-analysis-panel" aria-labelledby="stitch-result-distribution">
            <div className="stitch-analysis-panel-head"><h3 id="stitch-result-distribution">Sonuç dağılımı</h3><span>{data.played} maç</span></div>
            <div className="stitch-analysis-outcome-track" role="img" aria-label={`${data.wins} galibiyet, ${data.draws} beraberlik, ${data.losses} mağlubiyet`}>
              <span className="stitch-result-win" style={{width:`${percent(data.wins,data.played)}%`}}/>
              <span className="stitch-result-draw" style={{width:`${percent(data.draws,data.played)}%`}}/>
              <span className="stitch-result-loss" style={{width:`${percent(data.losses,data.played)}%`}}/>
            </div>
            <div className="stitch-analysis-outcome-legend">
              <span><i className="stitch-result-win"/>G {data.wins}</span>
              <span><i className="stitch-result-draw"/>B {data.draws}</span>
              <span><i className="stitch-result-loss"/>M {data.losses}</span>
            </div>
            <p className="scope-note">G/B/M yalnız doğrulanmış maçların nihai sonuçlarıdır.</p>
          </section>
          <section className="card stitch-analysis-panel" aria-labelledby="stitch-home-away">
            <div className="stitch-analysis-panel-head"><h3 id="stitch-home-away">Ev / deplasman</h3><span>Maç ve galibiyet</span></div>
            {[{label:"Ev sahibi",played:data.home_played,wins:data.home_wins},{label:"Deplasman",played:data.away_played,wins:data.away_wins}].map(row=>
              <div className="stitch-analysis-split" key={row.label}>
                <div><strong>{row.label}</strong><span>{row.played} maç · {row.wins} galibiyet</span></div>
                <div className="stitch-analysis-mini-track" role="img" aria-label={`${row.label}: ${row.played} maç, ${row.wins} galibiyet`}>
                  <span style={{width:`${percent(row.wins,row.played)}%`}}/>
                </div>
              </div>)}
            <p className="scope-note">Bir takım için maç sayısı sıfırsa yüzde veya başarı iddiası üretilmez.</p>
          </section>
        </div>
        <section className="card stitch-analysis-form" aria-labelledby="stitch-recent-form">
          <div className="stitch-analysis-panel-head"><h3 id="stitch-recent-form">Son maç formu</h3><span>Yeniden eskiye · en fazla 5 maç</span></div>
          {data.form.length ? <ol aria-label="Gerçek maç sonuçları" className="stitch-analysis-form-list">
            {data.form.slice(0,5).map((item,index)=>
              <li key={index} className={`stitch-form-result stitch-form-${["W","D","L"].includes(item.toUpperCase())?item.toLowerCase():"unknown"}`}
                title={formMeaning(item)} aria-label={`${index+1}. maç: ${formMeaning(item)}`}>{formLabel(item)}</li>)}
          </ol> : <p className="scope-note">Form dizisi kaynak API'de bulunmuyor.</p>}
          {data.warnings.length > 0 && <div className="stitch-analysis-warnings" role="status">
            <strong>Veri kapsamı uyarıları</strong>
            <ul>{data.warnings.map((message,index)=><li key={index}>{message}</li>)}</ul>
          </div>}
        </section>
      </>}
      <p className="scope-note">Kaynak: mevcut PostgreSQL üzerinden {leagueName} {season} takım performansı API'si. Korner, kart, şut ve oran bu endpoint'ten gelmez; kapsam dışında kalan veriler hesaplanmaz. Maç sonuçları geçmiş maçların tamamını temsil etmeyebilir.</p>
    </section>;
  }

  return <section className="explorer-stack" aria-label="Bundesliga takım performansı">
    <div className="list-toolbar card">
      <div>
        <strong>Takım istatistikleri · {leagueName}</strong>
        <span>Yalnızca doğrulanmış SQL maç sonuçları · {season}</span>
      </div>
      <form onSubmit={event => {
        event.preventDefault();
        if (team.trim()) setQuery(team.trim());
      }}>
        <label htmlFor="analysis-league-main">Lig</label>
        <select id="analysis-league-main" aria-label="Analiz ligi" value={league}
          onChange={event => resetScope(event.target.value, season)}>
          {LEAGUES.map(x=><option key={x.id} value={x.id}>{x.name}</option>)}
        </select>
        <label htmlFor="analysis-season-main">Sezon</label>
        <select id="analysis-season-main" aria-label="Analiz sezonu" value={season}
          onChange={event => resetScope(league, event.target.value)}>
          {SEASONS.map(x=><option key={x} value={x}>{x}</option>)}
        </select>
        <label htmlFor="bundesliga-team">Takım adı (kayıttaki tam isim)</label>
        <input id="bundesliga-team" value={team}
          onChange={event => setTeam(event.target.value)} maxLength={150}
          placeholder="Takım adı" />
        <button className="quiet-button" type="submit">Analiz et</button>
      </form>
    </div>
    {error ? <div className="card empty" role="alert">
      Takım verileri alınamadı. API veya veritabanı erişimini kontrol edin.
      <button className="quiet-button" onClick={() => setRetry(n => n + 1)}>
        Yeniden dene
      </button>
    </div> : data === null ? <div className="card empty" role="status">
      {query ? "Gerçek maç istatistikleri yükleniyor…" : "Lig, sezon ve tam takım adını seçerek analize başlayın."}
    </div> : data.played === 0 ? <div className="card empty">
      Bu takım için {leagueName} {season} kapsamında doğrulanmış SQL sonucu bulunamadı.
    </div> : <>
      <div className="grid performance-kpis">
        {[
          ["Maç", data.played], ["Galibiyet", data.wins],
          ["Beraberlik", data.draws], ["Mağlubiyet", data.losses],
          ["Atılan gol", data.goals_for], ["Yenilen gol", data.goals_against],
          ["Averaj", data.goal_difference],
        ].map(([label, value]) => <div className="card" key={label}>
          <div className="kpi-label">{label}</div>
          <div className="kpi-value">{value}</div>
        </div>)}
      </div>
      <div className="card">
        <strong>Ev / deplasman</strong>
        <p>Evde: {data.home_played} maç · {data.home_wins} galibiyet</p>
        <p>Deplasmanda: {data.away_played} maç · {data.away_wins} galibiyet</p>
        <p>Son 5 maç (yeniden eskiye): {data.form.join(" · ") || "—"}</p>
      </div>
    </>}
    <p className="scope-note">
      Kaynak: mevcut PostgreSQL'deki {leagueName} {season} doğrulanmış sonuçları.
      Eksik maçlar hesaplanmaz. Tahmin, bahis oranı veya uydurma veri gösterilmez.
    </p>
  </section>;
}
