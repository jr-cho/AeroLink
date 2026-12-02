import { expect, test, type Page } from "@playwright/test";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { bearingDeg } from "../src/pilot/guidance.ts";
import { NETWORK } from "./mock/backend.ts";
import { expandTrip, mapReady, mapSettled, openPilot, openSettings, openWhy, pickDestination, requestOrlando } from "./pilot-helpers.ts";
import { OPT_AI, PATH_AI, setupPilot, type PilotMock } from "./pilot-mock.ts";

// The pilot look (design spec .work/carplay-design-spec.md): Settings, the AI sheet, appearance, guidance, and a screenshot of
// every state at three sizes, day and night. Desktop project only (the sizes are set here).
const SHOTS = resolve(import.meta.dirname, "../../.work/keep/carplay");
const SIZES = [
  { name: "932x430", width: 932, height: 430 },
  { name: "1180x820", width: 1180, height: 820 },
  { name: "375x812", width: 375, height: 812 },
] as const;

const EVAL = JSON.parse(readFileSync(resolve(import.meta.dirname, "../../backend/eval-results/aerolink-gbm.json"), "utf8")).eta_overall_sim_held_out as { gbm_mean_error_s: number; cv_mean_error_s: number };

test.beforeEach(({}, info) => {
  test.skip(info.project.name !== "desktop-1440", "sizes are set by the test");
});

const screen = (page: Page) => page.getByTestId("pilot-screen");
const flavor = (page: Page) => page.getByTestId("map").getAttribute("data-flavor");
const mapBackground = (page: Page) => page.evaluate(() => (window as any).__map.getStyle().layers.find((l: any) => l.id === "background")?.paint["background-color"] ?? null);

test("Settings: Appearance switches Auto / Day / Night (class, map flavor, storage), and is remembered", async ({ page }) => {
  await page.clock.install({ time: new Date("2026-12-02T12:00:00-05:00") }); // Auto at noon in Florida: day
  await openPilot(page);
  await mapReady(page);
  await expect(screen(page)).not.toHaveClass(/night/);
  expect(await flavor(page)).toBe("light");
  const day = await mapBackground(page);
  await expect(page.getByRole("button", { name: "Settings" })).toBeVisible();
  await expect(page.getByTestId("night-toggle")).toHaveCount(0);

  await openSettings(page);
  await expect(page.getByRole("radio", { name: "Auto" })).toBeChecked();
  await page.getByRole("radio", { name: "Night" }).click();
  await expect(screen(page)).toHaveClass(/night/);
  await expect(page.getByRole("radio", { name: "Night" })).toBeChecked();
  await mapReady(page);
  expect(await flavor(page)).toBe("dark");
  expect(await mapBackground(page)).not.toBe(day);
  expect(await page.evaluate(() => localStorage.getItem("aerolink.pilot.night"))).toBe("1");

  await page.reload();
  await expect(screen(page)).toHaveClass(/night/); // remembered per device
  await openSettings(page);
  await page.getByRole("radio", { name: "Day" }).click();
  await expect(screen(page)).not.toHaveClass(/night/);
  expect(await page.evaluate(() => localStorage.getItem("aerolink.pilot.night"))).toBe("0");
  await page.getByRole("radio", { name: "Auto" }).click();
  expect(await page.evaluate(() => localStorage.getItem("aerolink.pilot.night"))).toBeNull();
});

test("Settings shows the connection, the aircraft and Leave aircraft; Escape and the close button close it", async ({ page }) => {
  await openPilot(page);
  await expect(page.getByTestId("settings-sheet")).toHaveCount(0);
  await openSettings(page);
  await expect(page.getByTestId("connection")).toHaveAttribute("data-state", "live");
  await expect(page.getByTestId("connection")).toContainText("Live");
  await expect(page.getByTestId("settings-sheet")).toContainText("Leave aircraft");
  await expect(page.getByTestId("pilot-bar")).toContainText("DEMO01");
  await page.keyboard.press("Escape");
  await expect(page.getByTestId("settings-sheet")).toHaveCount(0);
  await openSettings(page);
  await page.getByRole("button", { name: "Close Settings" }).first().click();
  await expect(page.getByTestId("settings-sheet")).toHaveCount(0);
});

test("Auto turns to night after sunset (Central Florida, device clock) until the pilot chooses", async ({ page }) => {
  await page.emulateMedia({ colorScheme: "light" }); // the device's dark-mode setting no longer decides
  await page.clock.install({ time: new Date("2026-12-02T19:00:00-05:00") }); // after a 17:30 sunset
  await openPilot(page);
  await mapReady(page);
  await expect(screen(page)).toHaveClass(/night/);
  expect(await flavor(page)).toBe("dark");
});

test("the AI sheet opens and closes, quotes the accuracy numbers from the eval file, and keeps the advisory line", async ({ page }) => {
  await openPilot(page);
  await page.getByRole("button", { name: "AI", exact: true }).click();
  const sheet = page.getByTestId("ai-sheet");
  await expect(sheet).toBeVisible();
  for (const h of ["Traffic prediction", "What it predicts", "How it learned", "How well it does", "What the colors mean", "Limits"]) await expect(sheet.getByRole("heading", { name: h })).toBeVisible();
  const acc = sheet.getByTestId("ai-accuracy");
  await expect(acc).toContainText(`about ${Math.round(EVAL.gbm_mean_error_s / 60)} min, against ${Math.round(EVAL.cv_mean_error_s / 60)} min`);
  await expect(acc).not.toContainText(" s)");
  await expect(acc).toContainText("on held-out simulated flights");
  await expect(sheet).toContainText("While you fly it may offer a faster route when corridors ahead are slow; you decide.");
  await expect(sheet).not.toContainText("beats");
  await expect(page.getByTestId("ai-advisory")).toHaveText("Prototype · advisory only · not certified · not for flight · not ATC");
  await expect(page.getByTestId("disclaimer-line")).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(sheet).toHaveCount(0);
  await page.getByRole("button", { name: "AI", exact: true }).click();
  await page.getByRole("button", { name: "Close AI" }).first().click();
  await expect(sheet).toHaveCount(0);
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

test("choosing a Favorites tile asks for routes straight away and shows the AI-predicted travel time", async ({ page }) => {
  const m = await openPilot(page);
  const tile = page.locator(".tile").first();
  await expect(tile.locator(".tile-time")).toHaveText("25 min"); // the mock's recommended option is 1500 s
  const before = m.routePosts.length;
  await tile.click();
  await expect(page.getByTestId("options")).toBeVisible();
  expect(m.routePosts.length).toBeGreaterThan(before);
  await expect(page.getByRole("button", { name: "Go", exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Back to destinations" }).click();
  await expect(page.getByRole("heading", { name: "Favorites" })).toBeVisible();
});

test("the map controls: re-center fits the route, 2D/3D pitches, plus and minus zoom", async ({ page }) => {
  await openPilot(page);
  await mapReady(page);
  await expect(page.getByTestId("connection")).toHaveCount(0); // moved into Settings
  await requestOrlando(page);
  await mapSettled(page, true);
  await page.evaluate(() => (window as any).__map.jumpTo({ center: [-90, 20], zoom: 3 }));
  await page.getByTestId("recenter").click();
  await expect.poll(() => page.evaluate(() => (window as any).__map.getZoom()), { timeout: 5000 }).toBeGreaterThan(5);

  await page.getByTestId("pitch-toggle").click();
  await expect.poll(() => page.evaluate(() => (window as any).__map.getPitch()), { timeout: 5000 }).toBeGreaterThan(40);
  await expect(page.getByTestId("pitch-toggle")).toHaveText("2D");
  await page.getByTestId("pitch-toggle").click();
  await expect.poll(() => page.evaluate(() => (window as any).__map.getPitch()), { timeout: 5000 }).toBeLessThan(1);

  const z = await page.evaluate(() => (window as any).__map.getZoom());
  await page.getByRole("button", { name: "Zoom in" }).click();
  await expect.poll(() => page.evaluate(() => (window as any).__map.getZoom()), { timeout: 5000 }).toBeGreaterThan(z + 0.5);
});

/** The aircraft marker's disc diameter in px (twice the circle radius of the own-aircraft layer). */
const puckDiameter = (page: Page) => page.evaluate(() => 2 * (window as any).__map.getPaintProperty("aircraft-puck", "circle-radius")[2]);

test("the aircraft marker grows with the zoom: at most 16 px zoomed all the way out, at least 30 px zoomed in (1180x820)", async ({ page }) => {
  await page.setViewportSize({ width: 1180, height: 820 });
  await openPilot(page, { basemap: true });
  await mapReady(page);
  await page.evaluate(() => (window as any).__map.jumpTo({ zoom: (window as any).__map.getMinZoom() }));
  await expect.poll(() => puckDiameter(page)).toBeLessThanOrEqual(16);
  await page.evaluate(() => (window as any).__map.jumpTo({ zoom: 13 }));
  await expect.poll(() => puckDiameter(page)).toBeGreaterThanOrEqual(30);
  const mid = await page.evaluate(() => { (window as any).__map.jumpTo({ zoom: 9 }); return 0; });
  void mid;
  const d9 = await puckDiameter(page);
  expect(d9).toBeGreaterThan(16);
  expect(d9).toBeLessThan(30);
});

/** Put the aircraft `t` of the way along a leg of the AI route, heading along it, and push a snapshot. */
function fly(m: PilotMock, from: string, to: string, t: number) {
  const c = (id: string) => NETWORK.features.find((f: any) => f.geometry.type === "Point" && f.properties.id === id)!.geometry.coordinates as [number, number];
  const [a, b] = [c(from), c(to)];
  m.aircraft = { ...m.aircraft, status: "flying", lon: a[0] + (b[0] - a[0]) * t, lat: a[1] + (b[1] - a[1]) * t, heading_deg: bearingDeg({ lon: a[0], lat: a[1] }, { lon: b[0], lat: b[1] }) };
  m.push();
}

test("guidance: maneuver card with shield, trip bar, compass, road pill, and the trip details", async ({ page }) => {
  const m = await openPilot(page);
  await requestOrlando(page);
  await page.getByRole("button", { name: "Go", exact: true }).click();
  await expect(page.getByTestId("flight-panel")).toBeVisible();
  fly(m, PATH_AI[2]!, PATH_AI[3]!, 0.5); // between Bartow and Lake Wales (SR-60), next the turn onto US-27
  await expect(page.getByTestId("maneuver")).toBeVisible();
  await expect(page.getByTestId("maneuver-area")).toContainText("Lake Wales");
  await expect(page.getByTestId("maneuver").locator("svg[data-shield]")).toHaveAttribute("aria-label", "US-27");
  await expect(page.getByTestId("road-pill")).toContainText("SR-60");
  await expect(page.getByTestId("compass")).toBeVisible();
  await expect(page.getByTestId("trip-arrival")).toContainText("arrival");
  await expect(page.getByTestId("trip-minutes")).toContainText("min");
  await expect(page.getByTestId("trip-distance")).toContainText("NM");
  await expect(page.getByTestId("pitch-toggle")).toHaveCount(0); // the left pills are hidden in guidance
  await expandTrip(page);
  await expect(page.getByTestId("trip-likely")).toContainText("likely");
  await expect(page.getByTestId("trip-likely")).toContainText(" to ");
  await expect(page.getByTestId("eta-live")).toBeVisible();
  await expect(page.getByRole("button", { name: "Settings" })).toBeVisible();
  await expect(page.getByRole("button", { name: "AI", exact: true })).toBeVisible();
});

for (const size of [SIZES[0], SIZES[2]]) {
  test(`End flight is in view without scrolling in the trip details at ${size.name}`, async ({ page }) => {
    await page.setViewportSize({ width: size.width, height: size.height });
    await openPilot(page);
    await requestOrlando(page);
    await page.getByRole("button", { name: "Go", exact: true }).click();
    await expect(page.getByTestId("flight-panel")).toBeVisible();
    await expandTrip(page);
    await expect(page.getByRole("button", { name: "End flight" })).toBeInViewport({ ratio: 1 });
  });
}

// Every state at every size, day and night, for the side-by-side review with the references.
for (const night of [false, true]) {
  for (const size of SIZES) {
    test(`screenshots ${size.name} ${night ? "night" : "day"}`, async ({ page }) => {
      test.setTimeout(180_000);
      const tag = night ? "night" : "day";
      const shot = async (state: string) => {
        await page.waitForTimeout(450); // the cards fade in
        await page.screenshot({ path: `${SHOTS}/${state}-${size.name}-${tag}.png` });
      };
      await page.setViewportSize({ width: size.width, height: size.height });
      await page.addInitScript((n) => { try { localStorage.setItem("aerolink.pilot.night", n); } catch { /* no storage */ } }, night ? "1" : "0"); // Day / Night chosen: screenshots must not depend on the clock

      // disclaimer first
      const m = await setupPilot(page, { paired: true, ackVersion: null, basemap: true });
      await page.goto("/pilot");
      await expect(page.getByTestId("disclaimer-modal")).toBeVisible();
      await shot("disclaimer");
      await page.getByRole("button", { name: "I understand" }).click();
      await expect(page.getByTestId("disclaimer-modal")).toBeHidden();
      await expect(page.getByRole("button", { name: "Settings" })).toBeVisible();
      await mapReady(page);
      await expect(page.locator(".tile .tile-time").first()).toHaveText("25 min");
      await mapSettled(page, false);
      await shot("browse");
      if (size.name === "1180x820") {
        await page.evaluate(() => (window as any).__map.jumpTo({ zoom: (window as any).__map.getMinZoom() }));
        await mapSettled(page, false);
        await shot("browse-zoomed-out");
        await page.evaluate(() => (window as any).__map.fire("zoom"));
        await page.getByTestId("recenter").click();
        await page.waitForTimeout(900);
        await mapSettled(page, false);
      }

      await page.getByRole("button", { name: "Search", exact: true }).click();
      await expect(page.getByTestId("destinations")).toBeVisible();
      await shot("search");
      await page.getByRole("button", { name: "Back", exact: true }).click();
      await page.getByRole("button", { name: "Destinations", exact: true }).click();
      await shot("destinations");
      await page.getByRole("button", { name: "Back", exact: true }).click();

      await page.getByRole("button", { name: "Settings" }).click();
      await shot("settings");
      await page.keyboard.press("Escape");
      await page.getByRole("button", { name: "AI", exact: true }).click();
      await shot("ai");
      await page.keyboard.press("Escape");

      await pickDestination(page, "Orlando Executive Airport");
      await expect(page.getByTestId("options")).toBeVisible();
      await mapSettled(page, true);
      await page.waitForTimeout(800);
      await mapSettled(page, true);
      await shot("preview");
      await openWhy(page);
      await shot("why");
      await page.getByRole("button", { name: "Back to the route options" }).click();

      await page.getByRole("button", { name: "Go", exact: true }).click();
      await expect(page.getByTestId("flight-panel")).toBeVisible();
      fly(m, PATH_AI[2]!, PATH_AI[3]!, 0.5);
      await expect(page.getByTestId("maneuver-area")).toContainText("Lake Wales");
      await page.waitForTimeout(1200);
      await mapSettled(page, true);
      await shot("guidance");
      await expandTrip(page);
      await shot("guidance-expanded");
      await page.getByRole("button", { name: "End flight" }).click();
      await expect(page.getByTestId("end-confirm")).toBeVisible();
      await shot("end-confirm");
      await page.getByRole("button", { name: "Keep flying" }).click();
      await page.getByRole("button", { name: "Hide trip details" }).click();

      m.land(true);
      await expect(page.getByTestId("result-card")).toBeVisible();
      await page.waitForTimeout(800);
      await mapSettled(page, false);
      await shot("landed");
    });
  }
}
