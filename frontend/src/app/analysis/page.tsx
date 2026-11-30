import { selectedTab } from "@/lib/navigation";
import Link from "next/link";
import { SectionTabs } from "@/components/section-tabs";
import View0 from "@/components/section-views/performance";
import View1 from "@/components/section-views/lessons";
import { R2Learning } from "@/components/r2-learning";
export default async function Page({ searchParams }: { searchParams: Promise<{ tab?: string | string[] }> }) {
  const active = selectedTab("analysis", (await searchParams).tab);
  return <div className="navy-phase3-page navy-p3-analysis">
    <SectionTabs section="analysis" active={active} />
    {active === "lessons" ? <View1 /> : <>
      <Link className="quiet-button" href="/team-performance">Takım performansı</Link>
      <R2Learning />
      <details className="stitch-analysis-technical">
        <summary>Önceki performans ve model kayıtları</summary>
        <div className="stitch-analysis-technical-content"><View0 strictResponse stitchTitle /></div>
      </details>
    </>}
  </div>;
}
