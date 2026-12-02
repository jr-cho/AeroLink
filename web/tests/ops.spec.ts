import { resolve } from "node:path";
import { expect, test } from "@playwright/test";
import { setup } from "./helpers.ts";
import type { MockBackend } from "./mock/backend.ts";
import { READYZ_DEGRADED } from "./mock/shapes.ts";

let b: MockBackend;

test.beforeEach(async ({ page }) => {
  b = await setup(page, { session: true, ackVersion: "2026-11-30" });
});

test("/ops shows the Simulation panel and the aircraft grid, with no map, no tabs and no live feed", async ({ page }) => {
  await page.goto("/ops");
  await expect(page.getByTestId("scenario-panel")).toBeVisible();
  await expect(page.getByTestId("scenario-current")).toHaveText("demo_congestion");
  await expect(page.getByTestId("scenario-state")).toHaveText("running");
  await expect(page.getByTestId("scenario-panel")).toContainText("Restart sends every demo aircraft back to its home pad.");
  await expect(page.getByTestId("aircraft-card")).toHaveCount(4);
  await expect(page.getByTestId("whoami")).toHaveText("Judge");
  await expect(page.getByRole("button", { name: "Log out" })).toBeVisible();
  // gone with the Ops cut: the map, the view tabs, the live pill and every panel that needed the live feed
  await expect(page.getByTestId("map")).toHaveCount(0);
  await expect(page.getByRole("navigation", { name: "Views" })).toHaveCount(0);
  await expect(page.getByTestId("connection")).toHaveCount(0);
  await expect(page.getByText(/Needs attention|Congestion hotspots|Flights board|Prediction vs actual/)).toHaveCount(0);
  expect(b.seen.filter((s) => /network|eval|accuracy/.test(s))).toEqual([]);
});

test("Restart sends PUT /api/scenario: the chosen scenario, or the current one when nothing is chosen", async ({ page }) => {
  await page.goto("/ops");
  await expect(page.getByTestId("scenario-current")).toHaveText("demo_congestion");
  await page.getByRole("button", { name: "Restart" }).click();
  await expect.poll(() => b.scenarioPuts).toEqual([{ name: "demo_congestion" }]);
  await expect(page.getByRole("status")).toHaveText("Restarted demo_congestion.");
  await page.getByRole("combobox", { name: "Scenario" }).selectOption("nominal_day");
  await page.getByRole("button", { name: "Restart" }).click();
  await expect.poll(() => b.scenarioPuts).toEqual([{ name: "demo_congestion" }, { name: "nominal_day" }]);
  await expect(page.getByTestId("scenario-current")).toHaveText("nominal_day");
});

test("a failed restart says so", async ({ page }) => {
  await page.route(/\/api\/scenario$/, (r) => r.fulfill({ status: 500, contentType: "application/json", body: JSON.stringify({ detail: "boom" }) }));
  await page.goto("/ops");
  await page.getByRole("button", { name: "Restart" }).click();
  await expect(page.getByRole("status")).toContainText("Could not restart the scenario");
});

test("/ops/aircraft and /ops/demo redirect to /ops", async ({ page }) => {
  for (const old of ["/ops/aircraft", "/ops/demo"]) {
    await page.goto(old);
    await expect(page).toHaveURL(/\/ops$/);
    await expect(page.getByTestId("scenario-panel")).toBeVisible();
  }
});

test("readyz forecaster cv + degraded shows the fallback badge; the AI model otherwise", async ({ page }) => {
  await page.goto("/ops");
  await expect(page.getByTestId("forecaster-badge")).toHaveText("AI model");
  b.readyz = READYZ_DEGRADED;
  await page.reload();
  await expect(page.getByTestId("forecaster-badge")).toHaveText("Fallback model (cv)");
});

test("screenshots: /ops at 1440 and 375, no horizontal scroll", async ({ page }) => {
  const OUT = resolve(import.meta.dirname, "../../.work/keep/ops-min");
  for (const [w, h] of [[1440, 900], [375, 740]] as const) {
    await page.setViewportSize({ width: w, height: h });
    await page.goto("/ops");
    await expect(page.getByTestId("aircraft-card").first().locator("img.qr")).toBeVisible();
    await expect(page.getByTestId("scenario-current")).toHaveText("demo_congestion");
    expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth), `no horizontal scroll ${w}`).toBeLessThanOrEqual(0);
    await page.screenshot({ path: `${OUT}/ops-${w}.png`, fullPage: true });
  }
});
