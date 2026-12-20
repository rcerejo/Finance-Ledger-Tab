import type { NextConfig } from "next";

const origin = new URL(process.env.FINANCE_API_ORIGIN ?? "http://127.0.0.1:8000");
if (!["http:", "https:"].includes(origin.protocol) || origin.username || origin.password || origin.pathname !== "/" || origin.search || origin.hash) {
  throw new Error("FINANCE_API_ORIGIN must be a plain HTTP(S) origin.");
}
const config: NextConfig = {
  poweredByHeader: false,
  async rewrites() {
    return ["/auth/:path*", "/api/:path*"].map((source) => ({ source, destination: origin.origin + source }));
  },
  async headers() {
    return [
      { source: "/:path*", headers: [{ key: "Referrer-Policy", value: "no-referrer" }, { key: "X-Content-Type-Options", value: "nosniff" }, { key: "X-Frame-Options", value: "DENY" }] },
      ...["/auth/:path*", "/api/:path*"].map((source) => ({source, headers: [{key: "Cache-Control", value: "private, no-store"}]})),
    ];
  },
};
export default config;
