"use client";
import { useCallback, useEffect, useState } from "react";
import { type Match } from "@/lib/matches";
import { formatMatchTime } from "@/lib/matches";
import { Segmented } from "@/components/ds/segmented";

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
  over_15: number; over_35: number; referee_samples: number;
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
  kickoff_utc: string | null;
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

type FilterState = {
  window: "5" | "10" | "20" | "all";
  venue: "all" | "home" | "away";
  competition: string;
  season: string;
  date_from: string;
  date_to: string;
};

export function MatchH2HAnalysis({ match }: { match: Match }) {
  const [data, setData] = useState<H2HResult | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [filters, setFilters] = useState<FilterState>({
    window: "all",
    venue: "all",
    competition: "",
    season: "",
    date_from: "",
    date_to: "",
  });
  const [retry, setRetry] = useState(0);

  const leagueKey = (() => {
    const LEAGUE_NAME_TO_KEY: Record<string, string> = {
      "Premier League": "en.pl",
      "La Liga": "es.1",
      "Bundesliga": "de.bl1",
      "Serie A": "it.1",
      "Ligue 1": "fr.1",
      "Pro League": "be.1",
      "Süper Lig": "tr.1",
      "Şampiyonlar Ligi": "uefa.cl",
      "Avrupa Ligi": "uefa.el",
      "Konferans Ligi": "uefa.ecl",
    };
    // match.league_id is the verified key (e.g. "en.pl"); fall back to league_name map.
    const key = (match as { league_id?: string | null; league_name?: string | null }).league_id ?? "";
    if (key) return key;
    const name = (match as { league_name?: string | null }).league_name ?? "";
    return LEAGUE_NAME_TO_KEY[name] || name;
  })();

  const fetchH2H = useCallback(async (signal: AbortSignal) => {
    if (!match.home_team || !match.away_team || !leagueKey || !match.start_time) throw new Error("Maç bilgisi yetersiz");
    const params = new URLSearchParams({
      home_team: match.home_team,
      away_team: match.away_team,
      league: leagueKey,
      as_of: match.start_time, match_id: match.id,
    });
    if (filters.window !== "all") params.set("window", filters.window);
    if (filters.venue !== "all") params.set("venue", filters.venue);
    if (filters.competition) params.set("competition", filters.competition);
    if (filters.season) params.set("season", filters.season);
    if (filters.date_from) params.set("date_from", filters.date_from);
    if (filters.date_to) params.set("date_to", filters.date_to);
    const res = await fetch(`/api/v1/h2h?${params.toString()}`, { cache: "no-store", signal });
    if (!res.ok) throw new Error("Karşılıklı geçmiş yüklenemedi");
    const json = await res.json();
    if (!json?.windows?.[filters.window] || !Array.isArray(json.matches) || !json.team_a || !json.team_b)
      throw new Error("Geçmiş yanıtı doğrulanamadı");
    if (!signal.aborted) setData(json);
  }, [match.id, match.home_team, match.away_team, leagueKey, match.start_time, filters]);

  useEffect(() => {
    const controller = new AbortController(); setData(null); setError(null);
    fetchH2H(controller.signal).catch((e) => {
      if (!controller.signal.aborted) setError(e instanceof Error ? e.message : "H2H yüklenemedi");
    });
    return () => {
      controller.abort();
    };
  }, [fetchH2H, retry]);

  if (error) {
    return (
      <section className="card empty" role="alert">
        <strong>Karşılıklı geçmiş</strong> {error} <button onClick={() => setRetry(n => n + 1)}>Tekrar dene</button>
      </section>
    );
  }
  if (!data) return <p role="status">Karşılıklı geçmiş yükleniyor…</p>;

  const w = (key: "5" | "10" | "20" | "all") => data.windows[key];
  const selectedWindow = w(filters.window);
  const venueLabel = (v: string) =>
    v === "home" ? data.team_a.name + " ev sahibi" : v === "away" ? data.team_a.name + " deplasmanda" : "Nötr";

  const statRow = (label: string, value: number | string | null, samples: number) => (
    <div key={label} className="center-statistics">
      <dt>{label}</dt>
      <dd>
        {!samples || value === null ? "–" : value}{` (örnek: ${samples})`}
      </dd>
    </div>
  );

  // Unique values for filter dropdowns
  const competitions = Array.from(new Set(data.matches.map((m) => m.competition).filter((c): c is string => !!c))).sort();
  const seasons = Array.from(new Set(data.matches.map((m) => m.season).filter((s): s is string => !!s))).sort();

  return (
    <section className="card insight-card" aria-labelledby="match-h2h-heading">
      <div className="section-kicker">KARŞILIKLI GEÇMİŞ (H2H)</div>
      <h2 className="section-title" id="match-h2h-heading">
        {data.team_a.name} <span>karşı</span> {data.team_b.name}
      </h2>
      <p className="scope-note">
        {data.total_h2h} geçmiş karşılaşma ({data.team_a.name} baz alınarak). Yalnızca bu maçtan önce oynananlar
        gösterilir; takımlar doğrulanmış kimlikle eşleştirilir.
      </p>

      {/* Filters */}
      <div className="flex flex-wrap gap-3 [&>div]:max-w-full [&>div]:overflow-x-auto" style={{ marginBottom: "12px" }}>
        <Segmented
          label="Pencere"
          value={filters.window}
          onChange={(v) => setFilters({ ...filters, window: v as FilterState["window"] })}
          options={[
            { value: "5", label: "Son 5" },
            { value: "10", label: "Son 10" },
            { value: "20", label: "Son 20" },
            { value: "all", label: "Tümü" },
          ]}
        />
        <Segmented
          label="Saha"
          value={filters.venue}
          onChange={(v) => setFilters({ ...filters, venue: v as FilterState["venue"] })}
          options={[
            { value: "all", label: "Hepsi" },
            { value: "home", label: "İç saha" },
            { value: "away", label: "Deplasman" },
          ]}
        />
        <div className="flex flex-col gap-1">
          <label className="text-[10px] uppercase text-muted-foreground">Sezon</label>
          <select
            value={filters.season ?? ""}
            onChange={(e) => setFilters({ ...filters, season: e.target.value })}
            className="text-xs rounded border px-2 py-1 bg-input"
          >
            <option value="">Hepsi</option>
            {seasons.map((s) => (
              <option key={s} value={s}>{s}</option>
            ))}
          </select>
        </div>
        <div className="flex flex-col gap-1">
          <label className="text-[10px] uppercase text-muted-foreground">Turnuva</label>
          <select
            value={filters.competition ?? ""}
            onChange={(e) => setFilters({ ...filters, competition: e.target.value })}
            className="text-xs rounded border px-2 py-1 bg-input"
          >
            <option value="">Hepsi</option>
            {competitions.map((c) => (
              <option key={c} value={c}>{c}</option>
            ))}
          </select>
        </div>
      </div>

      <div className="grid football-insights" style={{ gridTemplateColumns: "repeat(auto-fit, minmax(240px, 1fr))" }}>
        <section className="card">
          <div className="section-kicker">Sonuçlar ({filters.window === "all" ? "tüm zamanlar" : filters.window + " maç"})</div>
          {statRow("Galibiyet", selectedWindow.team_a_wins, selectedWindow.played)}
          {statRow("Beraberlik", selectedWindow.draws, selectedWindow.played)}
          {statRow("Mağlubiyet", selectedWindow.team_b_wins, selectedWindow.played)}
        </section>
        <section className="card">
          <div className="section-kicker">Gol</div>
          {statRow("Ort. atılan", selectedWindow.avg_goals_for, selectedWindow.played)}
          {statRow("Ort. yenen", selectedWindow.avg_goals_against, selectedWindow.played)}
          {([15,25,35] as const).map(line => {
            const over = selectedWindow[(`over_${line}`) as "over_15"|"over_25"|"over_35"];
            return statRow((line/10).toLocaleString("tr-TR")+" alt / üst", selectedWindow.played ? (selectedWindow.played-over)+" / "+over : null, selectedWindow.played);
          })}
          {statRow("Hakem", selectedWindow.referees.join(", ") || null, selectedWindow.referee_samples)}
          {statRow("Atılan gol",selectedWindow.goals_for,selectedWindow.played)}
          {statRow("Yenilen gol",selectedWindow.goals_against,selectedWindow.played)}
          {statRow("İki takım gol", selectedWindow.btts, selectedWindow.played)}
        </section>
        <section className="card">
          <div className="section-kicker">Korner ve kart (örnekli)</div>
          {statRow("Maç başına korner", selectedWindow.corners.avg, selectedWindow.corners.samples)}
          {statRow("İ.Y. korner", selectedWindow.first_half_corners.avg, selectedWindow.first_half_corners.samples)}
          {statRow("Sarı kart", selectedWindow.yellow_cards.avg, selectedWindow.yellow_cards.samples)}
          {statRow("Kırmızı kart", selectedWindow.red_cards.avg, selectedWindow.red_cards.samples)}
        </section>
      </div>

      <div className="section-kicker" style={{ marginTop: "12px", marginBottom: "8px" }}>
        Geçmiş karşılaşmalar ({data.matches.length})
      </div>
      <div className="center-statistics">
        {data.matches.map((m, i) => (
          <div key={`${m.date}-${i}`} className="h2h-row">
            <dt>{formatMatchTime(m.kickoff_utc)}</dt>
            <dd>
              {m.home_team} <strong>{m.home_score ?? "–"} – {m.away_score ?? "–"}</strong> {m.away_team}
              {m.venue && <span className="scope-note">({venueLabel(m.venue)})</span>}
              {m.competition && <span className="scope-note">· {m.competition}</span>}
              {m.season && <span className="scope-note">· {m.season}</span>}
              {m.referee && <span className="scope-note">· hakem: {m.referee}</span>}
            </dd>
          </div>
        ))}
        {data.matches.length === 0 && <p className="insight-empty">Filtreye uyan geçmiş karşılaşma bulunamadı.</p>}
      </div>
      {data.note && <p className="scope-note">{data.note}</p>}
    </section>
  );
}
