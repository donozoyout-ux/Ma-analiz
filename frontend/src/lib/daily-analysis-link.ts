import { archiveLeagues, archiveSeasons } from "./archive-scope";

export const cupLeagues = ["uefa.cl", "uefa.el", "uefa.ecl"] as const;
export const isCupLeague = (league: unknown) => cupLeagues.some(value => value === league);
export type DailyMatch = { league: string; season: string; day: string; home: string; away: string; matchId?: string };
export const validDay = (day: string) => /^\d{4}-\d{2}-\d{2}$/.test(day) &&
  Number.isFinite(Date.parse(day)) && new Date(day).toISOString().slice(0, 10) === day;

export function dailyMatch(params: Record<string, string | string[] | undefined>): DailyMatch | undefined {
  const { league, season, day, home_team, away_team, match_id } = params;
  if ((!archiveLeagues.some(value => value === league) && !isCupLeague(league)) || !archiveSeasons.some(value => value === season) ||
    (isCupLeague(league) && (season !== "2026-2027" || typeof match_id !== "string" || !/^fixture:openligadb:\d+$/.test(match_id))) ||
    typeof day !== "string" || !validDay(day) ||
    typeof home_team !== "string" || !home_team.trim() || home_team.length > 150 ||
    typeof away_team !== "string" || !away_team.trim() || away_team.length > 150 ||
    (match_id !== undefined && (typeof match_id !== "string" || !match_id.trim() || match_id.length > 200))) return;
  return { league: league as string, season: season as string, day, home: home_team, away: away_team, matchId: match_id };
}

export function dailyQuery(match: DailyMatch) {
  const params = new URLSearchParams({ league: match.league, season: match.season, day: match.day,
    home_team: match.home, away_team: match.away });
  if (match.matchId) params.set("match_id", match.matchId);
  return params;
}

export function dailyAnalysisHref(match: DailyMatch) {
  return match.matchId ? `/matches/${encodeURIComponent(match.matchId)}?${dailyQuery(match)}`
    : `/analysis?view=advanced&${dailyQuery(match)}`;
}
