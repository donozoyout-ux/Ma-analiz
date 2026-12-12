/** Server-side release gate shared by the primary routes and the V6 preview. */
export function v6ReadOnlyRelease() {
  return process.env.NODE_ENV === "production" &&
    process.env.V6_READ_ONLY_ENABLED === "1" &&
    process.env.MA_ANALIZ_WEB_READ_ONLY === "true";
}
