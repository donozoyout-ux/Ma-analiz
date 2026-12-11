import { notFound } from "next/navigation";
import { V6Preview } from "@/components/v6-preview";
export const dynamic = "force-dynamic";
export default function Page() {
  const local = process.env.NODE_ENV === "development" && process.env.V6_LOCAL_PREVIEW === "1" &&
    process.env.API_INTERNAL_URL === "http://127.0.0.1:8000";
  const release = process.env.NODE_ENV === "production" && process.env.V6_READ_ONLY_ENABLED === "1" &&
    process.env.MA_ANALIZ_WEB_READ_ONLY === "true";
  if (!local && !release) notFound();
  return <V6Preview local={local} />;
}
