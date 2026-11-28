import { defineConfig } from "@playwright/test";

// The full demo check against the REAL stack through Caddy. Run it with `scripts/demo.sh --check`, which starts the stack.
// Not part of `npm run test:e2e`.
export default defineConfig({
  testDir: ".",
  testMatch: /demo\.e2e\.ts/,
  outputDir: "../../test-results/demo-artifacts",
  timeout: 15 * 60_000,
  workers: 1,
  fullyParallel: false,
  retries: 0,
  reporter: [["list"]],
  use: {
    baseURL: process.env.E2E_BASE ?? "https://localhost",
    ignoreHTTPSErrors: true, // Caddy's local certificate is self-signed
    trace: "off",
    video: "off",
    screenshot: "off", // the test takes its own, with the password field masked
    launchOptions: { args: ["--use-gl=swiftshader", "--enable-unsafe-swiftshader", "--ignore-gpu-blocklist"] },
  },
});
