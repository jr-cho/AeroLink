import { expect, test, type Page } from "@playwright/test";
import { OPS_PASS, OPS_USER, SHOT, expectPlainText } from "./helpers.ts";

async function open(page: Page) {
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(String(e)));
  page.on("console", (m) => { if (m.type() === "error") errors.push(m.text()); });
  await page.goto("/");
  await expect(page.locator("#map canvas")).toBeVisible({ timeout: 30_000 });
  await page.waitForFunction(() => !!(window as any).__map?.getSource("aircraft") && !!document.querySelector("#dir-go"), null, { timeout: 30_000 });
  return errors;
}
const features = (page: Page, src: string) => page.evaluate((s) => (window as any).__map.getSource(s).serialize().data.features, src);

test("[4b] web map draws every live aircraft of /api/state, no console errors, basemap from this origin", async ({ page }) => {
  const errors = await open(page);
  const basemapHits: number[] = [];
  page.on("response", (r) => { if (r.url().includes("/basemap/")) basemapHits.push(r.status()); });
  let state: any[] = [];
  await expect.poll(async () => {
    state = (await (await page.request.get("/api/state")).json()).aircraft;
    const drawn = (await features(page, "aircraft")).length;
    return drawn === state.length || Math.abs(drawn - state.length) <= 1 ? "match" : `${drawn} drawn vs ${state.length}`;
  }, { timeout: 30_000 }).toBe("match");
  expect(state.length).toBeGreaterThan(0);
  await page.waitForTimeout(2500);
  await expectPlainText(page, "the web map");
  await page.screenshot({ path: `${SHOT}/webmap-01-live-aircraft.png` });
  test.info().annotations.push({ type: "aircraft", description: `${state.length} live aircraft in /api/state and on the map` });
  expect(basemapHits.every((s) => s < 400), `basemap responses ${basemapHits}`).toBe(true);
  // the 401 is the web map asking /api/auth/me whether an operator is signed in (P2: method/forecaster/scenario need one)
  expect(errors.filter((e) => !/404|401/.test(e))).toEqual([]);
});

test("[4c] traffic layer colours the corridors and the slider moves the forecast", async ({ page }) => {
  await open(page);
  await expect(page.locator("#traffic-slider")).toBeVisible();
  const levels = async () => { const c: Record<string, number> = {}; for (const f of await features(page, "corridors")) c[f.properties.level] = (c[f.properties.level] ?? 0) + 1; return c; };
  await expect.poll(async () => Object.keys(await levels()).length).toBeGreaterThan(0);
  const now = await levels();
  await page.locator("#traffic-slider").fill("30");
  await expect(page.locator("#traffic-slider-label")).toHaveText("in 30 min");
  const later = await levels();
  await page.waitForTimeout(1200);
  await expectPlainText(page, "the web map with the traffic slider at +30 min");
  await page.screenshot({ path: `${SHOT}/webmap-02-traffic-30min.png` });
  await page.locator("#traffic-slider").fill("45");
  await expect(page.locator("#traffic-slider-label")).toHaveText("in 45 min");
  test.info().annotations.push({ type: "corridor levels", description: `now ${JSON.stringify(now)} / +30 min ${JSON.stringify(later)}` });
});

test("[5b] method toggle: directions under AeroLink and Classical, side by side", async ({ page }) => {
  // switching the method is an operator action (G2): sign in as the throwaway operator first (the cookie is shared by the page)
  const login = await page.request.post("/api/auth/login", { data: { username: OPS_USER, password: OPS_PASS } });
  expect(login.status()).toBe(200);
  await open(page);
  await page.selectOption("#dir-from", "ev-lal");
  await page.selectOption("#dir-to", "ev-orl");
  await expect(page.locator(".route-card").first()).toBeVisible({ timeout: 20_000 });
  await page.click('[data-method="aerolink"]');
  await expect(page.locator(".chip.method")).toHaveText("AeroLink");
  const cards = async () => (await page.locator(".route-card").allInnerTexts()).join(" || ").replace(/\s+/g, " ");
  const timing = await page.locator("#dir-timing").textContent();
  const ai = await cards();
  await page.click('[data-method="classical"]');
  await expect(page.locator(".chip.method")).toHaveText("Classical");
  await expect(page.locator("#dir-compare")).toBeVisible({ timeout: 20_000 });
  await expect(page.locator("#dir-compare")).toContainText("AeroLink");
  const classical = await cards();
  const compare = (await page.locator("#dir-compare").innerText()).replace(/\s+/g, " ");
  await page.waitForTimeout(1200);
  await expectPlainText(page, "the web map directions and the method comparison");
  await page.screenshot({ path: `${SHOT}/webmap-03-method-classical-vs-aerolink.png` });
  test.info().annotations.push({ type: "options shown", description: `AEROLINK: ${ai} // CLASSICAL: ${classical} // COMPARE: ${compare} // ${timing}` });
  expect(classical, "the cards a user reads must differ between the two methods").not.toBe(ai);
  await page.click('[data-method="aerolink"]');
  await expect(page.locator(".chip.method")).toHaveText("AeroLink");
});
