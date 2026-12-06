import type { NextConfig } from "next";

// The website talks to the API at NEXT_PUBLIC_API_URL (set at build time).
const nextConfig: NextConfig = {
  distDir: process.env.NODE_ENV === "production" ? ".next-build" : ".next",
};
export default nextConfig;
