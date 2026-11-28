"use client";

import { useState, useEffect } from "react";
import { ArrowLeft, Calendar, Shield, Check, Loader2, X } from "lucide-react";
import { MatchCard } from "./match-card";
import { RecordsPanel } from "./records-panel";

const LEAGUES = [
  { key: "de.bl1", name: "Bundesliga", flag: "🇩🇪", api_id: "de.bl1" },
  { key: "en.pl", name: "Premier League", flag: "🇬🇧", api_id: "en.pl" },
  { key: "es.ll", name: "La Liga", flag: "🇪🇸", api_id: "es.ll" },
];

const SEASONS = ["2024-2025", "2025-2026", "2026-2027"];

export function BundesligaTeamPerformance() {
  const [league, setLeague] = useState<"de.bl1" | "en.pl" | "es.ll">("de.bl1");
  const [season, setSeason] = useState<"2024-2025" | "2025-2026" | "2026-2027">("2026-2027");
  const [team, setTeam] = useState<string>("");
  const [loading, setLoading] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);
  const [showEmpty, setShowEmpty] = useState<boolean>(true);
  const [stats, setStats] = useState<object | null>(null);

  const ligLabel = LEAGUES.find((l) => l.key === league)?.name ?? "Bundesliga";
  const seasonLabel = season;

  // Fetch team performance from API
  useEffect(() => {
    if (!team.trim()) {
      setStats(null);
      setShowEmpty(true);
      return;
    }
    setLoading(true);
    setError(null);
    setShowEmpty(false);
    fetch(`/api/v1/league/performance/team-performance?league=${league}&season=${season}&team=${encodeURIComponent(team)}`)
      .then((res) => {
        if (!res.ok) {
          throw new Error("API error: " + res.status);
        }
        return res.json();
      })
      .then((data) => {
        setStats(data);
        // Empty state if no verified results
        const hasNoResults = data?.warnings?.includes("NO_VERIFIED_RESULTS");
        setShowEmpty(hasNoResults);
      })
      .catch((err: Error) => {
        setError(err.message);
        setStats(null);
        setShowEmpty(true);
      })
      .finally(() => setLoading(false));
  }, [league, season, team]);

  // Reset stats when league or season changes (prevent stale data carry-over)
  useEffect(() => {
    if (showEmpty) {
      setStats(null);
    }
  }, [league, season, showEmpty]);

  if (loading) {
    return <div className="card"><Loader2 className="loader"/><span>Yükleniyor...</span></div>;
  }

  if (error) {
    return <div className="card alert"><X className="alert-icon"/><span>{error}</span></div>;
  }

  if (showEmpty || !stats) {
    return <div className="card empty">
      <Shield className="empty-icon"/>
      <h3>Veri bulunamadı</h3>
      <p>Seçilen lig ({ligLabel}) ve sezon ({seasonLabel}) için kanıtlanmış maç verisi yok.</p>
      <p className="scope-note">Sadece PostgreSQL'de kaydedilmiş, doğrulanmış FINAL skorlu maçlar gösterilir.</p>
    </div>;
  }

  const s = stats as Record<string, number | string | string[] | undefined>;
  const played: number = s.played ?? 0;
  const wins: number = s.wins ?? 0;
  const draws: number = s.draws ?? 0;
  const losses: number = s.losses ?? 0;
  const goals_for: number = s.goals_for ?? 0;
  const goals_against: number = s.goals_against ?? 0;
  const goal_difference: number = s.goal_difference ?? 0;
  const home_played: number = s.home_played ?? 0;
  const home_wins: number = s.home_wins ?? 0;
  const home_goals_for: number = s.home_goals_for ?? 0;
  const home_goals_against: number = s.home_goals_against ?? 0;
  const away_played: number = s.away_played ?? 0;
  const away_wins: number = s.away_wins ?? 0;
  const away_goals_for: number = s.away_goals_for ?? 0;
  const away_goals_against: number = s.away_goals_against ?? 0;
  const form: string[] = s.form ?? [];
  const matches_analyzed: number = s.matches_analyzed ?? 0;
  const totalGoals: number = goals_for + goals_against;

  // Derived values (type-safe)
  const formPreview: string = form.length > 0 ? form.slice(0, 5).join(" • ") : "—";
  const homeForm: string = home_wins > 0 ? "Evde dominant" : home_wins === 0 && home_played > 0 ? "Evde başarısız" : "Dengeli";
  const awayForm: string = away_wins > 0 ? "Deplasmanda başarılı" : away_wins === 0 && away_played > 0 ? "Deplasmanda başarısız" : "Dengeli";

  return <div className="card">
    <div className="section-kicker">LEAGUE & SEASON</div>
    <div className="grid small-grid">
      <div>
        <strong>Lig:</strong> {ligLabel}
      </div>
      <div>
        <strong>Sezon:</strong> {seasonLabel}
      </div>
    </div>
    <hr/>
    <div className="section-kicker">TAKIM ISTATİSTİKLERİ</div>
    <dl className="center-statistics">
      <div>
        <dt>Oynanan maç</dt>
        <dd>{played}</dd>
      </div>
      <div>
        <dt>Galibiyet</dt>
        <dd>{wins}</dd>
      </div>
      <div>
        <dt>Beraberlik</dt>
        <dd>{draws}</dd>
      </div>
      <div>
        <dt>Mağlubiyet</dt>
        <dd>{losses}</dd>
      </div>
      <div>
        <dt>Atılan gol</dt>
        <dd>{goals_for}</dd>
      </div>
      <div>
        <dt>Yenilen gol</dt>
        <dd>{goals_against}</dd>
      </div>
      <div>
        <dt>Gol ortalaması</dt>
        <dd>{totalGoals > 0 ? (goals_for / totalGoals * 100).toFixed(1) + "%" : "N/A"}</dd>
      </div>
      <div>
        <dt>Form (son 5)</dt>
        <dd>{formPreview}</dd>
      </div>
    </dl>
    <hr/>
    <div className="section-kicker">DAVİS PERFORMANSLARI</div>
    <dl className="center-statistics">
      <div>
        <dt>Ev performansı</dt>
        <dd>{home_played} oynandı, {home_wins} galibiyet</dd>
      </div>
      <div>
        <dt>Deplasman performansı</dt>
        <dd>{away_played} oynadı, {away_wins} galibiyet</dd>
      </div>
      <div>
        <dt>Maç sayısı (analiz)</dt>
        <dd>{matches_analyzed}</dd>
      </div>
    </dl>
    <hr/>
    <dl className="center-statistics">
      <div>
        <dt>Gol farkı</dt>
        <dd>{goal_difference}</dd>
      </div>
      <div>
        <dt>En son form</dt>
        <dd>{formPreview}</dd>
      </div>
    </dl>
  </div>;
}