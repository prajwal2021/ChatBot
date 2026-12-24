import type { NextConfig } from "next";

// On the server the app may live under a sub-path (e.g. /sa-staffing) behind nginx.
// The value must be the same at build time and at `next start`. Leave unset for local development.
const basePath = process.env.NEXT_BASE_PATH || undefined;

const nextConfig: NextConfig = {
  basePath,
  // the browser needs the sub-path too, to send signed-out users to /login
  env: { NEXT_PUBLIC_BASE_PATH: basePath ?? "" },
};

export default nextConfig;
