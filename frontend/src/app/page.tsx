import { FootballHome } from "@/components/football-home";
import { V6Preview } from "@/components/v6-preview";
import { v6ReadOnlyRelease } from "@/lib/v6-release";
export const dynamic = "force-dynamic";
export default function Dashboard() {
  return v6ReadOnlyRelease() ? <V6Preview local={false} /> : <FootballHome />;
}
