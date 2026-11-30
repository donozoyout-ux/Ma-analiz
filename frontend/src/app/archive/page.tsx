import { selectedTab } from "@/lib/navigation";
import { SectionTabs } from "@/components/section-tabs";
import View0 from "@/components/section-views/archive";
import View1 from "@/components/section-views/storage";
import { archiveScope } from "@/lib/archive-scope";
export default async function Page({ searchParams }: { searchParams: Promise<{ tab?: string | string[]; league?: string | string[]; season?: string | string[] }> }) {
 const params = await searchParams;
 const active = selectedTab("archive", params.tab);
 const scope = archiveScope(params.league, params.season);
 return <div className="navy-phase3-page navy-p3-archive"><SectionTabs section="archive" active={active} />{active === "storage" ? <View1 /> : <View0 key={`${scope.league}:${scope.season}`} {...scope} />}</div>;
}
