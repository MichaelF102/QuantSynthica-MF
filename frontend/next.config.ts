import type { NextConfig } from "next";

const dev = process.env.NODE_ENV !== "production";
const api = new URL(process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000").origin;
// The sign-in token lives in localStorage, so the CSP is what keeps an injected script from loading or phoning home:
// scripts only from this site, network calls only to this site and the API. Inline scripts stay allowed because Next.js
// writes its bootstrap inline (and so does the theme script in app/layout.tsx); dev mode also needs eval and the HMR socket.
const csp = [
  "default-src 'self'",
  `script-src 'self' 'unsafe-inline'${dev ? " 'unsafe-eval'" : ""}`,
  "style-src 'self' 'unsafe-inline'",
  "img-src 'self' data: blob:",
  "font-src 'self' data:",
  `connect-src 'self' ${api}${dev ? " ws: wss:" : ""}`,
  "object-src 'none'",
  "base-uri 'self'",
  "form-action 'self'",
  "frame-ancestors 'none'",
].join("; ");

const securityHeaders = [
  { key: "Content-Security-Policy", value: csp },
  { key: "X-Content-Type-Options", value: "nosniff" },
  { key: "Referrer-Policy", value: "strict-origin-when-cross-origin" },
  { key: "X-Frame-Options", value: "DENY" },
  { key: "Permissions-Policy", value: "camera=(), microphone=(), geolocation=()" },
];

const nextConfig: NextConfig = {
  /* config options here */
  cacheComponents: true,
  async headers() {
    return [{ source: "/:path*", headers: securityHeaders }];
  },
  partialPrefetching: true,
  // Platform pages read live data and the URL on every request. The default dev-time check for instant navigations would flag every one of them
  // on each page load; only segments that opt in with `export const instant` are validated.
  experimental: { instantInsights: { validationLevel: "manual-warning" } },
  turbopack: {
    rules: {
      "*.css": {
        loaders: ["@tailwindcss/turbopack"],
        as: "*.css",
      },
    },
  },
};

export default nextConfig;
