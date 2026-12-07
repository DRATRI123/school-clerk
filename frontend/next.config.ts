import type { NextConfig } from "next";

// Static export: the same build is served by Nginx in the cloud and bundled
// into the Tauri desktop app (no Node server needed).
const nextConfig: NextConfig = {
  output: "export",
  trailingSlash: true,
  images: { unoptimized: true },
  reactStrictMode: true,
};

export default nextConfig;
