import type { NextConfig } from "next";

// The website talks to the API at NEXT_PUBLIC_API_URL (set at build time).
const nextConfig: NextConfig = {
  // Local production builds go to .next-build so they don't clash with `next dev`;
  // Vercel expects the standard .next folder.
  distDir: process.env.NODE_ENV === "production" && !process.env.VERCEL ? ".next-build" : ".next",
};
export default nextConfig;
