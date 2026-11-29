import { defineConfig, devices } from "@playwright/test";
import base from "./playwright.config.ts";

// Only the ADS-B-down pilot check; scripts/e2e_check.py (13b) runs it while the feed is unreachable.
export default defineConfig({
  ...base,
  testMatch: /adsbdown\.feed\.ts/,
  projects: [{ name: "adsbdown", use: { ...devices["Desktop Chrome"] } }],
  reporter: [["list"], ["json", { outputFile: `${process.env.E2E_OUT ?? "../../../.work/e2e-results/adhoc"}/playwright-adsbdown.json` }]],
});
