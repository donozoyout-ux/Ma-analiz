"use client";
import { useCallback, useEffect, useState } from "react";
import { type Match } from "@/lib/matches";
import { formatMatchTime } from "@/lib/matches";

export type H2HWindow = {
  played: number;
  team_a_wins: number;
  draws: number;
  team_b_wins: number;
  team_a: string;
  team_b: string;
  goals_for: number;
  goals_against: number;
  avg_goals_for: number | null;
  avg_goals_against: number | null;
  over_25: number;
  under_25: number;
  btts: number;
  corners: { total: number | null; samples: number; avg: number | null };
  first_half_corners: { total: number | null; samples: number; avg: number | null };
  yellow_cards: { total: number | null; samples: number; avg: number | null };
  red_cards: { total: number | null; samples: number; avg: number | null };
  referees: string[];
};

export type H2HMatchRow = {
  date: string | null;
  home_team: string;
  away_team: string;
  home_score: number | null;
  away_score: number | null;
  status: string;
  competition: string | null;
  season: string | null;
  league: string | null;
  venue: string;
  corners: { home: number | null; away: number | null } | null;
  referee: string | null;
};

export type H2HResult = {
  team_a: { name: string; id: number | null };
  team_b: { name: string; id: number | null };
  as_of: string;
  total_h2h: number;
  windows: { all: H2HWindow; "5": H2HWindow; "10": H2HWindow; "20": H2HWindow };
  matches: H2HMatchRow[];
  note: string;
};

export function MatchH2HAnalysis({ match }: { match: Match }) {
  const [data, setData] = useState<H2HResult | null>(null);
  const [error, setError] = useState<string | null>(null);

  const fetchH2H = useCallback(async () => {
    if (!match.home_team || !match.away_team || !match.league_id) return;
    const params = new URLSearchParams({
      home_team: match.home_team,
      away_team: match.away_team,
      league: match.league_id,
      as_of: match.start_time,
    });
    const res = await fetch(`/api/v1/h2h?${params.toString()}`, { cache: "no-store" });
    if (!res.ok) throw new Error("Karşılıklı geçmiş yüklenemedi");
    setData(await res.json());
  }, [match.home_team, match.away_team, match.league_id, match.start_time]);

  useEffect(() => {
    fetchH2H().catch((e) => setError(e instanceof Error ? e.message : "H2H yüklenemedi"));
  }, [fetchH2H]);

  if (error) {
    return (
      <section className="card empty" role="alert">
        <strong>Karşılıklı geçmiş</strong> {error}
      </section>
    );
  }
  if (!data) return null;

  const w = (key: string) => data.windows[key];
  const venueLabel = (v: string) =>
    v === "home" ? data.team_a.name + " ev sahibi" : v === "away" ? data.team_a.name + " deplasmanda" : "Nötr";

  const statRow = (label: string, value: number | null, samples: number) => (
    <div key={label} className="center-statistics">
      <dt>{label}</dt>
      <dd>
        {value === null ? "–" : value}{samples ? ` (örnek: ${samples})` : ""}
      </dd>
    </div>
  );

  return (
    <section className="card insight-card" aria-labelledby="match-h2h-heading">
      <div className="section-kicker">KARŞILIQLI GEÇMİŞ (H2H)</div>
      <h2 className="section-title" id="match-h2h-heading">
        {data.team_a.name} <span>karşı</span> {data.team_b.name}
      </h2>
      <p className="scope-note">
        {data.total_h2h} geçmiş karşılaşma ({data.team_a.name} baz alınarak). Yalnızca bu maçtan önce oynananlar
        gösterilir; takımlar doğrulanmış kimlikle eşleştirilir.
      </p>
      <div className="grid football-insights" style={{ gridTemplateColumns: "repeat(auto-fit, minmax(240px, 1fr))" }}>
        <section className="card">
          <div className="section-kicker">Sonuçlar (tüm zamanlar)</div>
          {statRow("Galibiyet", data.windows.all.team_a_wins, data.windows.all.played)}
          {statRow("Beraberlik", data.windows.all.draws, data.windows.all.played)}
          {statRow("Mağlubiyet", data.windows.all.team_b_wins, data.windows.all.played)}
        </section>
        <section className="card">
          <div className="section-kicker">Gol (tüm zamanlar)</div>
          {statRow("Ort. atılan", data.windows.all.avg_goals_for, data.windows.all.played)}
          {statRow("Ort. yenen", data.windows.all.avg_goals_against, data.windows.all.played)}
          {statRow("2.5 üst", data.windows.all.over_25, data.windows.all.played)}
          {statRow("İki takım gol", data.windows.all.btts, data.windows.all.played)}
        </section>
        <section className="card">
          <div className="section-kicker">Korner ve kart (örnekli)</div>
          {statRow("Maç başına korner", data.windows.all.corners.avg, data.windows.all.corners.samples)}
          {statRow("İ.Y. korner", data.windows.all.first_half_corners.avg, data.windows.all.first_half_corners.samples)}
          {statRow("Sarı kart", data.windows.all.yellow_cards.avg, data.windows.all.yellow_cards.samples)}
          {statRow("Kırmızı kart", data.windows.all.red_cards.avg, data.windows.all.red_cards.samples)}
        </section>
      </div>
      <div className="center-meta">
        <span>Pencreler:</span>
        {["5", "10", "20", "all"].map((k) => (
          <span key={k} className="badge">
            {k === "all" ? "Tümü" : `Son ${k}`}: {w(k).played} maç
          </span>
        ))}
      </div>
      <div className="section-kicker" style={{ marginTop: "12px" }}>Geçmiş karşılaşmalar</div>
      <div className="center-statistics">
        {data.matches.map((m, i) => (
          <div key={`${m.date}-${i}`} className="h2h-row">
            <dt>{formatMatchTime(m.date ?? "")}</dt>
            <dd>
              {m.home_team} <strong>{m.home_score ?? "–"} – {m.away_score ?? "–"}</strong> {m.away_team}
              {m.venue && <span className="scope-note">({venueLabel(m.venue)})</span>}
              {m.competition && <span className="scope-note">· {m.competition}</span>}
              {m.referee && <span className="scope-note">· hakem: {m.referee}</span>}
            </dd>
          </div>
        ))}
        {data.matches.length === 0 && <p className="insight-empty">Geçmiş karşılaşma bulunamadı.</p>}
      </div>
      {data.note && <p className="scope-note">{data.note}</p>}
    </section>
  );
}
