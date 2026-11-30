import type { NextConfig } from "next";

// In production the browser calls /api on this site and Next forwards it to the
// backend's private address (API_INTERNAL_URL, e.g. "passport-studio-api:10000").
const backend = process.env.API_INTERNAL_URL;
const target = backend && (/^https?:\/\//.test(backend) ? backend : `http://${backend}`);

const nextConfig: NextConfig = {
  distDir: process.env.NODE_ENV === "production" ? ".next-build" : ".next",
  experimental: { proxyTimeout: 120_000 },
  async rewrites() {
    return target ? [{ source: "/api/:path*", destination: `${target}/api/:path*` }] : [];
  },
};
export default nextConfig;
