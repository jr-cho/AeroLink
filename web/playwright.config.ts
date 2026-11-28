import { defineConfig } from "@playwright/test";

// Tests run against `vite preview` (production build) with every /api call and /ws/live mocked in the test.
// Each PW_PORT (default 4173) gets its own build folder and artifacts folder, so parallel runs never share a server.
const PORT = process.env.PW_PORT ?? "4173";
const OUT = PORT === "4173" ? "dist" : `dist-${PORT}`;
const BASE = `http://localhost:${PORT}`;

const use = { launchOptions: { args: ["--use-gl=swiftshader", "--enable-unsafe-swiftshader", "--ignore-gpu-blocklist"] } };

export default defineConfig({
  testDir: "tests",
  testMatch: /.*\.spec\.ts/,
  outputDir: PORT === "4173" ? "test-results/artifacts" : `test-results/artifacts-${PORT}`,
  timeout: 30_000,
  reporter: [["list"]],
  use: { baseURL: BASE },
  projects: [
    // Desktop runs every spec; tablet and phone run the layout spec (disclaimer line, screenshots, no horizontal scroll).
    { name: "desktop-1440", use: { ...use, viewport: { width: 1440, height: 900 } } },
    { name: "tablet-768", testMatch: /(pilot-)?layout\.spec\.ts/, use: { ...use, viewport: { width: 768, height: 1024 } } },
    { name: "phone-375", testMatch: /(pilot-)?layout\.spec\.ts/, use: { ...use, viewport: { width: 375, height: 740 } } },
  ],
  // Build first: `vite preview` serves the build folder. `vite build` skips tsc.
  webServer: { command: `npx vite build --outDir ${OUT} --emptyOutDir && npx vite preview --outDir ${OUT} --port ${PORT} --strictPort`, url: BASE, reuseExistingServer: false, timeout: 120_000 },
});
