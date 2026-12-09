import { notFound } from "next/navigation";
import { V6Preview } from "@/components/v6-preview";
export const dynamic = "force-dynamic";
export default function Page() {
  if (process.env.NODE_ENV !== "development" || process.env.V6_LOCAL_PREVIEW !== "1" ||
      process.env.API_INTERNAL_URL !== "http://127.0.0.1:8000") notFound();
  return <V6Preview />;
}
