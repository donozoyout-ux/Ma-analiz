export const archiveLeagues = ["de.bl1", "en.pl", "es.1", "fr.1", "it.1", "be.1", "tr.1"] as const;
export const archiveSeasons = ["2024-2025", "2025-2026", "2026-2027", "2027-2028"] as const;

export function archiveScope(league?: string | string[], season?: string | string[]) {
  return {
    league: archiveLeagues.find(value => value === league) ?? "de.bl1",
    season: archiveSeasons.find(value => value === season) ?? "2024-2025",
  };
}

export function archiveHref(league: typeof archiveLeagues[number]) {
  const season = league === "tr.1" ? "2025-2026" : "2026-2027";
  return `/archive?league=${league}&season=${season}`;
}
