/** A bulletin may be ready before its verified archive/catalog is available. */
export function acceptsV6Summary(summary: unknown, local: boolean): boolean {
  if (!summary || typeof summary !== "object") return false;
  const value = summary as { status?: unknown; publishable?: unknown; production?: unknown };
  if (value.publishable !== false) return false;
  return local
    ? value.status === "ISOLATED_SOURCE_REPORTED_PREVIEW" && value.production === "NO_GO"
    : value.status === "VERIFIED_R2_READ_ONLY" || value.status === "V6_BULLETIN_READY";
}
