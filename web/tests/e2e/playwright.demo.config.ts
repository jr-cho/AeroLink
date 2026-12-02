import { defineConfig } from "@playwright/test";

// The full demo check (PLAN section 5) against the REAL stack through Caddy. No web server is started here: run it with
// `scripts/demo.sh --check` (which brings the stack up, sets E2E_BASE / E2E_OPS_PASSWORD / E2E_SPEED, then runs
//   cd web && npx playwright test -c tests/e2e/playwright.demo.config.ts).
// Not part of `npm run test:e2e` (that config only matches *.spec.ts against mocks).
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
