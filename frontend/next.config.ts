import type { NextConfig } from "next";
const isProduction = process.env.NODE_ENV === "production";
const configuredApi = process.env.API_INTERNAL_URL?.trim();
const apiTarget = configuredApi || "http://127.0.0.1:8000";
const apiOrigin = apiTarget.includes("://") ? apiTarget : `http://${apiTarget}`;
const parsedApiOrigin = new URL(apiOrigin);
if (isProduction && configuredApi && !["http:", "https:"].includes(parsedApiOrigin.protocol)) {
  throw new Error("API_INTERNAL_URL must use HTTP or HTTPS.");
}
const nextConfig: NextConfig = {
  reactStrictMode: true,
  outputFileTracingRoot: process.cwd(),
  output: "standalone",
  async redirects() {
    if (process.env.MA_ANALIZ_STORAGE_MODE !== 'r2_only') return []
    const routes = [
      ['/matches/:id', '/mac-analisti?mac=:id'], ['/matches', '/mac-merkezi'],
      ['/analysis', '/mac-analisti'], ['/archive', '/arsiv'], ['/odds', '/oran-analizi'],
      ['/performance', '/performans'], ['/predictions', '/performans'], ['/coupons', '/mac-merkezi'],
      ['/management', '/sistem'], ['/settings', '/sistem'], ['/system', '/sistem'],
      ['/storage', '/arsiv'], ['/lessons', '/model'], ['/europe', '/mac-merkezi'],
      ['/team-performance', '/mac-analisti'], ['/stitch-preview', '/genel-bakis'],
    ]
    return [
      { source: '/matches', has: [{ type: 'query' as const, key: 'tab', value: 'odds' }],
        destination: '/oran-analizi', permanent: false },
      ...routes.map(([source, destination]) => ({source, destination, permanent: false})),
    ]
  },
  async rewrites() {
    return [
      { source: "/api/v1/:path*", destination: `${apiOrigin}/api/v1/:path*` },
      { source: "/health/live", destination: `${apiOrigin}/health/live` },
    ];
  },
};
export default nextConfig;
