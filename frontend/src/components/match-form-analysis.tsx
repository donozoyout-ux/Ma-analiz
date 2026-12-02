"use client";

import { useEffect, useState } from "react";
import { istanbulDay, type Match } from "@/lib/matches";
import { archiveLeagues, archiveSeasons } from "@/lib/archive-scope";
import { TeamAnalysisCard, type TeamProfile } from "./team-analysis-card";
import styles from "./r2-learning.module.css";

type AnalysisMatch = Pick<Match, "league_id" | "season" | "start_time" | "home_team" | "away_team">;

export function MatchFormAnalysis({ match }: { match: AnalysisMatch }) {
  const { league_id, season, start_time, home_team, away_team } = match;
  const day = istanbulDay(start_time);
  const available = archiveLeagues.some(league => league === league_id)
    && archiveSeasons.some(value => value === season)
    && Boolean(day) && !(league_id === "tr.1" && season === "2026-2027");
  const [state, setState] = useState<{ teams?: TeamProfile[]; error?: string }>();

  useEffect(() => {
    if (!available || !league_id || !season) return;
    const controller = new AbortController();
    const query = new URLSearchParams({ league: league_id, season, day, home: home_team, away: away_team,
      include_technical: "true" });
    fetch(`/api/v1/analysis/r2/compare?${query}`, { cache: "no-store", signal: controller.signal })
      .then(async response => {
        if (!response.ok) throw new Error(response.status === 422
          ? "Bu maçın takımları için doğrulanmış arşiv örneklemi bulunamadı."
          : "Doğrulanmış form arşivine ulaşılamadı.");
        const report = await response.json();
        const teams = report?.teams ?? report?.profiles;
        if (!Array.isArray(teams) || teams.length !== 2) throw new Error("Form örneklemi alınamadı.");
        if (!controller.signal.aborted) setState({ teams });
      })
      .catch(error => { if (!controller.signal.aborted) setState({ error: error.message }); });
    return () => controller.abort();
  }, [available, league_id, season, day, home_team, away_team]);

  return <section className={styles.root} aria-labelledby="match-team-analysis-heading">
    <h2 id="match-team-analysis-heading">Takım analizi</h2>
    {!available ? <p className={styles.muted}>Bu maç için kullanılabilir lig ve sezon arşivi bulunamadı.</p>
      : state?.teams ? <div className={styles.comparison}>
        {state.teams.map(team => <TeamAnalysisCard key={team.team} team={team} />)}
      </div> : state?.error ? <p role="status">{state.error}</p> : <p role="status">Takım örneklemi okunuyor…</p>}
  </section>;
}
