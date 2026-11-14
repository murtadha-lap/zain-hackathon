import type { NextConfig } from "next"

const backendUrl = process.env.BACKEND_URL ?? "http://localhost:8000"

const securityHeaders = [
  { key: "X-Content-Type-Options", value: "nosniff" },
  { key: "X-Frame-Options", value: "DENY" }, // the app is never embedded: no clickjacking
  { key: "Referrer-Policy", value: "strict-origin-when-cross-origin" },
]

const nextConfig: NextConfig = {
  poweredByHeader: false,
  async headers() {
    return [{ source: "/:path*", headers: securityHeaders }]
  },
  // Same-origin proxy to FastAPI so the httpOnly auth cookie is first-party.
  async rewrites() {
    return [{ source: "/api/:path*", destination: `${backendUrl}/api/:path*` }]
  },
  // A triage by a slow model can take minutes; the proxy's default would cut the call after 30 seconds.
  experimental: { proxyTimeout: 300_000 },
  // Dev-only "N" badge: keep it off the sidebar's account button (bottom-left).
  devIndicators: { position: "bottom-right" },
  // Standalone server for the Docker image only (it needs symlinks, which Windows blocks by default).
  output: process.env.NEXT_OUTPUT === "standalone" ? "standalone" : undefined,
}

export default nextConfig
