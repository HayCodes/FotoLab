import type { NextConfig } from "next";

// STATIC_EXPORT=1 builds plain HTML/JS into out/, which the backend serves
// itself (one container for Cloud Run). The browser then calls /api on the same site.
const nextConfig: NextConfig = process.env.STATIC_EXPORT === "1"
  ? { output: "export", images: { unoptimized: true } }
  : { distDir: process.env.NODE_ENV === "production" ? ".next-build" : ".next" };
export default nextConfig;
