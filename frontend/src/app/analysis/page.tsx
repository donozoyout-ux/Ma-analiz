import { V6Preview } from "@/components/v6-preview";
import { v6ReadOnlyRelease } from "@/lib/v6-release";
import { selectedTab } from "@/lib/navigation";
import Link from "next/link";
import styles from "@/components/r2-learning.module.css";
import { SectionTabs } from "@/components/section-tabs";
import View0 from "@/components/section-views/performance";
import View1 from "@/components/section-views/lessons";
import { R2Learning } from "@/components/r2-learning";
import { AdvancedMatchAnalysis } from "@/components/advanced-match-analysis";
import { archiveScope } from "@/lib/archive-scope";
import { dailyMatch } from "@/lib/daily-analysis-link";
import { R2DailyBulletin } from "@/components/r2-daily-bulletin";
export const dynamic = "force-dynamic";
export default async function Page({ searchParams }: { searchParams: Promise<Record<string, string | string[] | undefined>> }) {
  if (v6ReadOnlyRelease()) return <V6Preview local={false} initialSection="Model ve Öğrenme" />;
  const params = await searchParams;
  const active = selectedTab("analysis", params.tab);
  const scope = archiveScope(params.league, params.season ?? "2026-2027");
  const season = scope.league === "tr.1" && scope.season >= "2026-2027" ? "2025-2026" :
    scope.season === "2027-2028" ? "2026-2027" : scope.season;
  const team = (value: string | string[] | undefined) => typeof value === "string" ? value.slice(0, 150) : "";
  const day = typeof params.day === "string" && /^\d{4}-\d{2}-\d{2}$/.test(params.day) ? params.day : undefined;
  const initial = {league: scope.league, season, day, home: team(params.home), away: team(params.away)};
  const advanced = params.view === "advanced";
  const daily = dailyMatch(params);
  const invalidDaily = advanced && [params.home_team, params.away_team, params.match_id].some(value => value !== undefined) && !daily;
  const advancedQuery = new URLSearchParams({ view: "advanced", league: scope.league, season: scope.season });
  if (initial.home) advancedQuery.set("home", initial.home);
  if (initial.away) advancedQuery.set("away", initial.away);
  if (initial.day) advancedQuery.set("day", initial.day);
  return <div className="navy-phase3-page navy-p3-analysis">
    <SectionTabs section="analysis" active={active} />
    {active === "lessons" ? <View1 /> : advanced ? <>
      <Link className="quiet-button" href="/analysis">Maç analizi V1</Link>
      {invalidDaily && <p role="alert">Günlük maç bağlantısının lig, sezon, tarih veya takım bilgisi geçersiz.</p>}
      <AdvancedMatchAnalysis key={JSON.stringify([initial, daily])} daily={daily} initial={{...initial, season: scope.season}} />
    </> : <>
      <nav className={styles.actions} aria-label="Analiz görünümleri">
        <Link className="quiet-button" href="/team-performance">Takım performansı</Link>
        <Link className="quiet-button" href={`/analysis?${advancedQuery}`}>Gelişmiş analiz</Link>
      </nav>
      <R2Learning key={JSON.stringify(initial)} initial={initial} />
      <R2DailyBulletin initialLeague={typeof params.league === "string" ? scope.league : undefined} initialDay={day} />
      <details className="stitch-analysis-technical">
        <summary>Önceki performans ve model kayıtları</summary>
        <div className="stitch-analysis-technical-content"><View0 strictResponse stitchTitle /></div>
      </details>
    </>}
  </div>;
}
