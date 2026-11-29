import { selectedTab } from "@/lib/navigation";
import { SectionTabs } from "@/components/section-tabs";
import View0 from "@/components/section-views/performance";
import View1 from "@/components/section-views/lessons";
export default async function Page({ searchParams }: { searchParams: Promise<{ tab?: string | string[] }> }) {
 const active = selectedTab("analysis", (await searchParams).tab);
 return <div className="navy-phase3-page navy-p3-analysis"><SectionTabs section="analysis" active={active} />{active === "lessons" ? <View1 /> : <View0 strictResponse stitchTitle />}</div>;
}
