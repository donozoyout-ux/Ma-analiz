import { V6Preview } from "@/components/v6-preview";
import { v6ReadOnlyRelease } from "@/lib/v6-release";
import { selectedTab } from "@/lib/navigation";
import { SectionTabs } from "@/components/section-tabs";
import View0 from "@/components/section-views/system";
import View1 from "@/components/section-views/settings";
export const dynamic = "force-dynamic";
export default async function Page({ searchParams }: { searchParams: Promise<{ tab?: string | string[] }> }) {
  if (v6ReadOnlyRelease()) return <V6Preview local={false} initialSection="Sistem" />;
 const active = selectedTab("management", (await searchParams).tab);
 return <><SectionTabs section="management" active={active} />{active === "settings" ? <View1 /> : <View0 />}</>;
}
