import { V6Preview } from "@/components/v6-preview";
import { v6ReadOnlyRelease } from "@/lib/v6-release";
import { selectedTab } from "@/lib/navigation";
import { SectionTabs } from "@/components/section-tabs";
import View0 from "@/components/section-views/predictions";
import View1 from "@/components/section-views/coupons";
import { DailyPredictions } from "@/components/daily-predictions";
import { dailyMatch } from "@/lib/daily-analysis-link";
export const dynamic = "force-dynamic";
export default async function Page({ searchParams }: { searchParams: Promise<Record<string, string | string[] | undefined>> }) {
  if (v6ReadOnlyRelease()) return <V6Preview local={false} initialSection="Maç Analisti" />;
 const params = await searchParams;
 const active = selectedTab("predictions", params.tab);
 const match = dailyMatch(params);
 return <div className="navy-phase3-page navy-p3-predictions"><SectionTabs section="predictions" active={active} />
  {active === "coupons" ? <View1 /> : <>
   <View0 />
   <DailyPredictions key={JSON.stringify(match)} match={match} />
  </>}
 </div>;
}
