export type Metric = { sample: number; average_total: number | null; average_for: number | null; average_against: number | null };
export type Summary = {
  source: string; match_count: number; metrics: Record<"corners" | "yellows" | "reds", Metric>;
  last_observed_at: string | null; note: string;
  archive_integrity: string; verified_r2_partitions: number;
};
export type Match = {
  id: string; date: string; league_id: string; season: string;
  home_team: string; away_team: string;
  home_corners: number | null; away_corners: number | null;
  home_yellows: number | null; away_yellows: number | null;
  home_reds: number | null; away_reds: number | null;
};
export type MatchResponse = {items: Match[]; next_offset: number | null};

function asNumber(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) && value >= 0 ? value : null;
}
export function safeSummary(value: unknown): value is Summary {
  if (!value || typeof value !== "object") return false;
  const s = value as Partial<Summary>;
  return Number.isSafeInteger(s.match_count) && s.match_count! >= 0 &&
    Number.isSafeInteger(s.verified_r2_partitions) && s.verified_r2_partitions! >= 0 &&
    s.source === "football-data.co.uk" && ["VERIFIED_R2_LEDGER", "NO_VERIFIED_ARCHIVE_ROWS"].includes(s.archive_integrity ?? "") && !!s.metrics &&
    (["corners", "yellows", "reds"] as const).every(name => {
      const m = s.metrics?.[name]; return !!m && Number.isSafeInteger(m.sample) && m.sample >= 0 && m.sample <= s.match_count! &&
        (m.average_total === null || asNumber(m.average_total) !== null) &&
        (m.average_for === null || asNumber(m.average_for) !== null) &&
        (m.average_against === null || asNumber(m.average_against) !== null);
    });
}
export function safeMatches(value: unknown): value is MatchResponse {
  if (!value || typeof value !== "object") return false;
  const r = value as Partial<MatchResponse>;
  return Array.isArray(r.items) && (r.next_offset === null || (Number.isSafeInteger(r.next_offset) && r.next_offset! >= 0)) &&
    r.items.every((m: Match) => m && typeof m.id === "string" && typeof m.date === "string" &&
      typeof m.home_team === "string" && typeof m.away_team === "string" &&
      ["en.pl","de.bl1","es.ll"].includes(m.league_id) && ["2024-2025","2025-2026","2026-2027"].includes(m.season) &&
      (["home_corners","away_corners","home_yellows","away_yellows","home_reds","away_reds"] as const)
        .every(key => m[key] === null || (Number.isSafeInteger(m[key]) && m[key]! >= 0 && m[key]! <= 100)));
}

