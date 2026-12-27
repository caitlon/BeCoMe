import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import fs from "node:fs";
import path from "node:path";

// The e2e suite serves the app over HTTPS (see frontend/scripts/e2e-cert.mjs for why the
// session cookies require it). Everyday `npm run dev` stays on plain HTTP.
//
// The switch is this environment variable, set by `npm run dev:e2e`, rather than the mere
// presence of the certificate: keying it on the file would mean that running e2e once
// silently turns every later `npm run dev` into an HTTPS server, and the developer who
// wonders why their browser now warns about the certificate has nothing to grep for.
const certDir = path.resolve(import.meta.dirname, ".certs");
const keyFile = path.join(certDir, "localhost-key.pem");
const certFile = path.join(certDir, "localhost-cert.pem");
const https = process.env.E2E_HTTPS
  ? {
      key: fs.readFileSync(keyFile),
      cert: fs.readFileSync(certFile),
      // HTTP/1.1 only. Vite offers HTTP/2 first, and over it a browser now and then loses one of
      // the hundreds of modules of a page, which then stays blank: Firefox on the CI runner in 6
      // of 3000 page loads and WebKit on macOS in 20 of 242, against none over HTTP/1.1.
      ALPNCallback: ({ protocols }: { protocols: string[] }) =>
        protocols.find((name) => name === "http/1.1"),
    }
  : undefined;

export default defineConfig({
  server: {
    // Loopback only, for every run: the proxy below leads to the local API, which runs
    // with the developer's real .env (under e2e, a test API with rate limiting off and a
    // fixed SECRET_KEY), and no other host on the network should reach it.
    // `npx vite --host` exposes it for one run, to view the pages from another device;
    // signing in there fails, because the session cookies are Secure and a LAN address
    // over plain HTTP is not a secure context.
    // "localhost" rather than a fixed address: Vite binds the first loopback address it
    // resolves to (::1 on macOS), and the browsers and Playwright's readiness probe try
    // the address over both families until one answers.
    host: "localhost",
    port: Number(process.env.E2E_PORT ?? 8080),
    // An e2e run waits at this very port, and Vite would otherwise move to the next free one.
    strictPort: !!process.env.E2E_HTTPS,
    https,
    proxy: {
      "/api/v1": {
        // Plain HTTP on purpose even when the dev server itself is on TLS: this hop stays
        // inside the machine, and terminating TLS here would mean the API needs its own
        // certificate for a connection no browser ever sees. What the browser sees is
        // the connection above, and that is what decides whether a Secure cookie is
        // stored.
        target: `http://localhost:${process.env.E2E_API_PORT ?? 8000}`,
        changeOrigin: true,
      },
    },
  },
  plugins: [react()],
  resolve: {
    alias: {
      "@": path.resolve(import.meta.dirname, "./src"),
    },
  },
});
