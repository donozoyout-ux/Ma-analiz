import { SectionTabs } from "@/components/section-tabs";
import {MatchCenterDetail} from "@/components/match-center-detail";
import { AdvancedMatchAnalysis } from "@/components/advanced-match-analysis";
import { dailyAnalysisHref, dailyMatch } from "@/lib/daily-analysis-link";

export default async function MatchDetail({params,searchParams}:{params:Promise<{id:string}>;searchParams:Promise<Record<string,string|string[]|undefined>>}) {
 const {id}=await params;const query=await searchParams;
 const daily=dailyMatch(query);
 if(daily?.matchId && (daily.matchId===id || encodeURIComponent(daily.matchId)===id)) return <>
  <SectionTabs section="matches" active="detail" detailHref={dailyAnalysisHref(daily)} />
  <AdvancedMatchAnalysis daily={daily} initial={daily} />
 </>;
 return <><SectionTabs section="matches" active="detail" detailHref={`/matches/${id}`} /><header className="topbar"><div><div className="eyebrow">MAÇ ANALİSTİ / MAÇ DETAYI</div><h1 className="title">Maç Analiz Detayı</h1><p className="page-intro">Kaynağı belli veriler, aynı maç kimliğiyle.</p></div></header><MatchCenterDetail id={id} source={query.source==="history"?"history":"all"}/></>;
}
