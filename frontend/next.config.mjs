const API = process.env.API_INTERNAL_URL || "http://localhost:8000";

/** @type {import('next').NextConfig} */
const nextConfig = {
  output: "standalone",
  poweredByHeader: false,
  async rewrites() {
    // Browser talks only to the Next.js origin; /api/* is proxied to FastAPI.
    // This keeps the auth cookie same-origin (no CORS needed).
    return [{ source: "/api/:path*", destination: `${API}/api/:path*` }];
  },
};
export default nextConfig;
