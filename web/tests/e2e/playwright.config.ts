import { defineConfig, devices } from "@playwright/test";

// End-to-end tests against the REAL stack (docker compose up): scripts/e2e.sh sets E2E_BASE, E2E_USER, E2E_PASS, E2E_OUT.
const base = process.env.E2E_BASE ?? "https://localhost";
const out = process.env.E2E_OUT ?? "../../../.work/e2e-results/adhoc";
const gpu = { args: ["--use-gl=swiftshader", "--enable-unsafe-swiftshader", "--ignore-gpu-blocklist"] };
const creds = { username: process.env.E2E_USER ?? "", password: process.env.E2E_PASS ?? "" };

export default defineConfig({
  testDir: ".",
  testMatch: /.*\.e2e\.ts/,
  outputDir: `${out}/pw-artifacts`,
  timeout: 180_000,
  workers: 1,
  fullyParallel: false,
  retries: 0,
  reporter: [["list"], ["json", { outputFile: `${out}/playwright.json` }]],
  use: { baseURL: base, ignoreHTTPSErrors: true, viewport: { width: 1280, height: 800 }, launchOptions: gpu },
  projects: [
    { name: "webmap", testMatch: /webmap\.e2e\.ts/, use: { httpCredentials: creds } },
    { name: "ops", testMatch: /ops\.e2e\.ts/, use: { httpCredentials: creds } },
    // The phone has no dashboard login: the pilot paths are exempt from basic auth (user decision).
    { name: "atc", testMatch: /atc\.e2e\.ts/, timeout: 240_000 },
    // The AI features: the disclaimer, the Ops overview, the pilot's ADS-B traffic (the phone pages build their own iPhone context).
    { name: "ai", testMatch: /ai\.e2e\.ts/, use: { httpCredentials: creds } },
    // Watches for reroute proposals (never forces one) and drives them through approve, answer and record; up to E2E_REROUTE_WINDOW_S.
    { name: "reroute", testMatch: /reroute\.e2e\.ts/, timeout: (Number(process.env.E2E_REROUTE_WINDOW_S ?? 600) + 420) * 1000 },
    { name: "pilot", testMatch: /pilot\.e2e\.ts/, use: { ...devices["iPhone 15"], browserName: "chromium", defaultBrowserType: "chromium", launchOptions: gpu } },
  ],
});
