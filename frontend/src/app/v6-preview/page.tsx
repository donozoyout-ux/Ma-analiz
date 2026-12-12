import { notFound } from "next/navigation";
import { V6Preview } from "@/components/v6-preview";
import { v6ReadOnlyRelease } from "@/lib/v6-release";
export const dynamic = "force-dynamic";
export default function Page() {
  const local = process.env.NODE_ENV === "development" && process.env.V6_LOCAL_PREVIEW === "1" &&
    process.env.API_INTERNAL_URL === "http://127.0.0.1:8000";
  const release = v6ReadOnlyRelease();
  if (!local && !release) notFound();
  return <V6Preview local={local} />;
}
