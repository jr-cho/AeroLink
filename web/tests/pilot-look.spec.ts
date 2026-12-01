import { expect, test, type Page } from "@playwright/test";
import { resolve } from "node:path";
import { mapReady, mapSettled, openPilot, requestOrlando } from "./pilot-helpers.ts";
import { OPT_AI } from "./pilot-mock.ts";

// The car-navigation look: night mode, the Go button and the floating controls. Desktop project only (the sizes are set here).
const SHOTS = resolve(import.meta.dirname, "../../.work/keep/pilot-look");
const SIZES = [
  { name: "phone-landscape-932x430", width: 932, height: 430 },
  { name: "tablet-1180x820", width: 1180, height: 820 },
  { name: "phone-portrait-375x812", width: 375, height: 812 },
] as const;

test.beforeEach(({}, info) => {
  test.skip(info.project.name !== "desktop-1440", "sizes are set by the test");
});

const screen = (page: Page) => page.getByTestId("pilot-screen");
const flavor = (page: Page) => page.getByTestId("map").getAttribute("data-flavor");
const mapBackground = (page: Page) => page.evaluate(() => (window as any).__map.getStyle().layers.find((l: any) => l.id === "background")?.paint["background-color"] ?? null);

test("night mode: follows the system, the toggle flips class and map flavor and is remembered", async ({ page }) => {
  await page.emulateMedia({ colorScheme: "light" });
  await openPilot(page);
  await mapReady(page);
  await expect(screen(page)).not.toHaveClass(/night/);
  expect(await flavor(page)).toBe("light");
  const day = await mapBackground(page);

  await page.getByTestId("night-toggle").click();
  await expect(screen(page)).toHaveClass(/night/);
  await expect(page.getByTestId("night-toggle")).toHaveAttribute("aria-pressed", "true");
  await mapReady(page);
  expect(await flavor(page)).toBe("dark");
  expect(await mapBackground(page)).not.toBe(day);
  expect(await page.evaluate(() => localStorage.getItem("aerolink.pilot.night"))).toBe("1");

  await page.reload();
  await expect(screen(page)).toHaveClass(/night/); // remembered per device
  await page.getByTestId("night-toggle").click();
  await expect(screen(page)).not.toHaveClass(/night/);
  expect(await page.evaluate(() => localStorage.getItem("aerolink.pilot.night"))).toBe("0");
});

test("night mode follows prefers-color-scheme: dark until the pilot chooses", async ({ page }) => {
  await page.emulateMedia({ colorScheme: "dark" });
  await openPilot(page);
  await mapReady(page);
  await expect(screen(page)).toHaveClass(/night/);
  expect(await flavor(page)).toBe("dark");
});

test("Go starts the flight with the selected option", async ({ page }) => {
  const m = await openPilot(page);
  await requestOrlando(page);
  await expect(page.getByRole("button", { name: "Use this route" })).toHaveCount(0);
  await page.getByRole("button", { name: "Go", exact: true }).click();
  await expect(page.getByTestId("flight-panel")).toBeVisible();
  expect(m.flightPosts).toHaveLength(1);
  expect(m.flightPosts[0]).toMatchObject({ option_id: OPT_AI });
});

test("the floating controls: callsign chip, status dot, re-center fits the route", async ({ page }) => {
  await openPilot(page);
  await mapReady(page);
  await expect(page.getByTestId("pilot-bar")).toContainText("Leave aircraft");
  await expect(page.getByTestId("connection")).toHaveAttribute("data-state", "live");
  await requestOrlando(page);
  await mapSettled(page, true);
  await page.evaluate(() => (window as any).__map.jumpTo({ center: [-90, 20], zoom: 3 }));
  await page.getByTestId("recenter").click();
  await expect.poll(() => page.evaluate(() => (window as any).__map.getZoom()), { timeout: 5000 }).toBeGreaterThan(5);
});

for (const night of [false, true]) {
  for (const size of SIZES) {
    test(`screenshots ${size.name} ${night ? "night" : "day"}`, async ({ page }) => {
      test.setTimeout(90_000);
      await page.setViewportSize({ width: size.width, height: size.height });
      await page.emulateMedia({ colorScheme: night ? "dark" : "light" });
      await openPilot(page, { basemap: true });
      await mapReady(page);
      await requestOrlando(page);
      await mapSettled(page, true);
      await expect(page.getByTestId("disclaimer-line")).toBeInViewport();
      await page.screenshot({ path: `${SHOTS}/${size.name}-${night ? "night" : "day"}-options.png` });
      await page.getByRole("button", { name: "Go", exact: true }).click();
      await expect(page.getByTestId("flight-panel")).toBeVisible();
      await mapSettled(page, true);
      await page.screenshot({ path: `${SHOTS}/${size.name}-${night ? "night" : "day"}-flight.png` });
    });
  }
}

for (const size of [SIZES[0], SIZES[2]]) {
  test(`End flight is in view without scrolling during a flight at ${size.name}`, async ({ page }) => {
    await page.setViewportSize({ width: size.width, height: size.height });
    await openPilot(page);
    await requestOrlando(page);
    await page.getByRole("button", { name: "Go", exact: true }).click();
    await expect(page.getByTestId("flight-panel")).toBeVisible();
    await expect(page.getByRole("button", { name: "End flight" })).toBeInViewport({ ratio: 1 });
  });
}
