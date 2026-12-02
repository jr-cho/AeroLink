import { expect, test, type Page } from "@playwright/test";
import { resolve } from "node:path";
import { mapReady, openPilot, requestOrlando } from "./pilot-helpers.ts";
import type { PilotMock } from "./pilot-mock.ts";

// The traffic prediction horizon (AI sheet): Now / 15 min / 30 min for the map colors and the route options. Mocked API.
// Screenshots go to .work/reroute/screens (not a baseline).
const SHOTS = resolve(import.meta.dirname, "../../.work/reroute/screens");

test.beforeEach(({}, info) => {
  test.skip(info.project.name !== "desktop-1440", "sizes are set by the test");
});

const sheet = (page: Page) => page.getByTestId("ai-sheet");
const openAi = async (page: Page) => {
  if (!(await sheet(page).isVisible())) await page.getByRole("button", { name: "AI", exact: true }).click();
  await expect(sheet(page)).toBeVisible();
};
const closeAi = async (page: Page) => {
  await page.keyboard.press("Escape");
  await expect(sheet(page)).toHaveCount(0);
};
const choose = async (page: Page, label: "Now" | "15 min" | "30 min") => {
  await openAi(page);
  await sheet(page).getByRole("radio", { name: label }).click();
};

/** Corridor level per "from->to" as the map layer holds it. */
const corridorLevelsOnMap = (page: Page) =>
  page.evaluate(async () => {
    const data = await (window as any).__map.getSource("corridors").getData();
    return Object.fromEntries(data.features.filter((f: any) => f.properties.kind === "corridor").map((f: any) => [`${f.properties.from}->${f.properties.to}`, f.properties.level]));
  });

/** What the mock says each corridor is at a horizon. */
function expected(m: PilotMock, field: "now" | "in_15_min" | "in_30_min"): Record<string, string> {
  const worst: Record<string, string> = {};
  const rank = { low: 0, moderate: 1, heavy: 2 } as Record<string, number>;
  for (const e of m.traffic().edges as any[]) {
    const [a, b] = e.edge.split("->");
    for (const k of [`${a}->${b}`, `${b}->${a}`]) if (!worst[k] || rank[e[field]]! > rank[worst[k]]!) worst[k] = e[field];
  }
  return worst;
}

async function mapMatches(page: Page, m: PilotMock, field: "now" | "in_15_min" | "in_30_min") {
  const want = expected(m, field);
  await expect
    .poll(async () => {
      const got = await corridorLevelsOnMap(page);
      // the map layer is keyed by the network's own from->to; every corridor must carry the horizon's worst level of its pair
      return Object.entries(got).every(([k, lv]) => {
        const [a, b] = k.split("->");
        return lv === (want[k] ?? want[`${b}->${a}`]);
      });
    })
    .toBe(true);
}

test("before a flight the AI sheet has the picker (default 15 min) and the map follows it", async ({ page }) => {
  const m = await openPilot(page);
  await mapReady(page);
  await openAi(page);
  const group = sheet(page).getByRole("radiogroup", { name: "Traffic prediction" });
  await expect(group).toBeVisible();
  await expect(group.getByRole("radio")).toHaveCount(3);
  await expect(group.getByRole("radio", { name: "15 min" })).toBeChecked();
  await expect(sheet(page)).toContainText("How far ahead the AI predicts traffic for the map and your route options.");
  for (const r of await group.getByRole("radio").all()) expect((await r.boundingBox())!.height).toBeGreaterThanOrEqual(48);
  await mapMatches(page, m, "in_15_min");
  await group.getByRole("radio", { name: "30 min" }).click();
  await expect(group.getByRole("radio", { name: "30 min" })).toBeChecked();
  await mapMatches(page, m, "in_30_min");
  await group.getByRole("radio", { name: "Now" }).click();
  await mapMatches(page, m, "now");
});

test("route requests carry the horizon, and choosing another one with options on screen asks again", async ({ page }) => {
  const m = await openPilot(page);
  await choose(page, "30 min");
  await closeAi(page);
  await requestOrlando(page);
  const orlando = () => m.routePosts.filter((b) => b.destination_node === "ev-orl");
  expect(orlando().at(-1)!.traffic_horizon_min).toBe(30);
  await expect(page.getByTestId("horizon-line")).toHaveText("Traffic predicted 30 min ahead");
  const before = orlando().length;
  const firstId = orlando().at(-1)!.request_id;
  // the line opens the AI sheet; picking Now asks again for the same destination
  await page.getByTestId("horizon-line").click();
  await expect(sheet(page)).toBeVisible();
  await sheet(page).getByRole("radio", { name: "Now" }).click();
  await expect.poll(() => orlando().length).toBe(before + 1);
  const again = orlando().at(-1)!;
  expect(again.traffic_horizon_min).toBe(0);
  expect(again.request_id).not.toBe(firstId);
  await closeAi(page);
  await expect(page.getByTestId("options")).toBeVisible();
  await expect(page.getByTestId("horizon-line")).toHaveText("Traffic as it is now");
  await expect(page.getByTestId("option-recommended").locator("input")).toBeChecked(); // the selection reset to the recommended one
  expect(m.routePosts.every((b) => [0, 15, 30].includes(b.traffic_horizon_min))).toBe(true);
});

test("the choice survives a reload, and everything works when localStorage throws", async ({ page }) => {
  await openPilot(page);
  await choose(page, "Now");
  await page.reload();
  await expect(page.getByRole("button", { name: "Settings" })).toBeVisible();
  await openAi(page);
  await expect(sheet(page).getByRole("radio", { name: "Now" })).toBeChecked();
});

test("works when localStorage throws", async ({ page }) => {
  await page.addInitScript(() => {
    const boom = () => {
      throw new Error("blocked");
    };
    Object.defineProperty(window, "localStorage", { get: boom, configurable: true });
  });
  const m = await openPilot(page);
  await openAi(page);
  await expect(sheet(page).getByRole("radio", { name: "15 min" })).toBeChecked();
  await sheet(page).getByRole("radio", { name: "30 min" }).click();
  await expect(sheet(page).getByRole("radio", { name: "30 min" })).toBeChecked();
  await closeAi(page);
  await requestOrlando(page);
  expect(m.routePosts.at(-1)!.traffic_horizon_min).toBe(30);
});

test("while flying the picker is hidden and the AI sheet explains who chooses", async ({ page }) => {
  const m = await openPilot(page);
  await requestOrlando(page);
  await page.getByRole("button", { name: "Go", exact: true }).click();
  await expect(page.getByTestId("flight-panel")).toBeVisible();
  expect(m.flight).not.toBeNull();
  await openAi(page);
  await expect(sheet(page).getByRole("radiogroup")).toHaveCount(0);
  await expect(page.getByTestId("horizon-flying")).toHaveText("While you fly, AeroLink chooses: your route is colored by the traffic predicted for when you reach each corridor.");
  await expect(sheet(page)).not.toContainText("How far ahead the AI predicts traffic for the map and your route options.");
  // the mock flight is about 25 min from landing: the rest of the network is read at 30 min
  await mapMatches(page, m, "in_30_min");
});

test("screenshots: the AI sheet before and while flying, day and night, two sizes", async ({ page }) => {
  test.setTimeout(120_000);
  const sizes = [
    { name: "375x812", width: 375, height: 812 },
    { name: "1180x820", width: 1180, height: 820 },
  ];
  for (const night of [false, true]) {
    // Day / Night chosen, not the clock (init scripts run in order on every load, so the last one added wins)
    await page.addInitScript((n) => { try { localStorage.setItem("aerolink.pilot.night", n); } catch { /* no storage */ } }, night ? "1" : "0");
    for (const s of sizes) {
      await page.setViewportSize({ width: s.width, height: s.height });
      const m = await openPilot(page);
      await mapReady(page);
      await openAi(page);
      await page.waitForTimeout(700); // the sheet fades in
      await page.screenshot({ path: `${SHOTS}/horizon-before-${s.name}-${night ? "night" : "day"}.png` });
      await closeAi(page);
      await requestOrlando(page);
      await page.getByRole("button", { name: "Go", exact: true }).click();
      await expect(page.getByTestId("flight-panel")).toBeVisible();
      expect(m.flight).not.toBeNull();
      await openAi(page);
      await page.waitForTimeout(700);
      await page.screenshot({ path: `${SHOTS}/horizon-flying-${s.name}-${night ? "night" : "day"}.png` });
    }
  }
});
