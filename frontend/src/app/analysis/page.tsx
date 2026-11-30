import { selectedTab } from "@/lib/navigation";
import Link from "next/link";
import { SectionTabs } from "@/components/section-tabs";
import View0 from "@/components/section-views/performance";
import View1 from "@/components/section-views/lessons";
import { R2Learning } from "@/components/r2-learning";
import { archiveScope } from "@/lib/archive-scope";
export default async function Page({ searchParams }: { searchParams: Promise<Record<string, string | string[] | undefined>> }) {
  const params = await searchParams;
  const active = selectedTab("analysis", params.tab);
  const scope = archiveScope(params.league, params.season ?? "2026-2027");
  const season = scope.league === "tr.1" && scope.season >= "2026-2027" ? "2025-2026" :
    scope.season === "2027-2028" ? "2026-2027" : scope.season;
  const team = (value: string | string[] | undefined) => typeof value === "string" ? value.slice(0, 150) : "";
  const day = typeof params.day === "string" && /^\d{4}-\d{2}-\d{2}$/.test(params.day) ? params.day : undefined;
  const initial = {league: scope.league, season, day, home: team(params.home), away: team(params.away)};
  return <div className="navy-phase3-page navy-p3-analysis">
    <SectionTabs section="analysis" active={active} />
    {active === "lessons" ? <View1 /> : <>
      <Link className="quiet-button" href="/team-performance">Takım performansı</Link>
      <R2Learning key={JSON.stringify(initial)} initial={initial} />
      <details className="stitch-analysis-technical">
        <summary>Önceki performans ve model kayıtları</summary>
        <div className="stitch-analysis-technical-content"><View0 strictResponse stitchTitle /></div>
      </details>
    </>}
  </div>;
}
