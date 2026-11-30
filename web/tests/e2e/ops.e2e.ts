/** The ATC scope (/ops) against the real stack (E6.14 UI): sign in at /login, flights sidebar, detail + what-if, bell, status, sign out. */
import { expect, test, type Page } from "@playwright/test";
import { OPS_PASS, OPS_USER, SHOT, dismissOpsNotice, expectPlainText, operatorApi, planFlightFor } from "./helpers.ts";

let helper: Awaited<ReturnType<typeof planFlightFor>> | undefined;
test.afterEach(async () => { await helper?.end(); helper?.unit.kill(); helper = undefined; });

async function signIn(page: Page) {
  await page.goto("/ops");
  await expect(page, "without a session /ops goes to the login page").toHaveURL(/\/login/);
  await page.fill("#username", OPS_USER);
  await page.fill("#password", OPS_PASS);
  await page.click("#signin");
  await expect(page).toHaveURL(/\/ops$/, { timeout: 30_000 });
  await dismissOpsNotice(page);
}
async function open(page: Page) {
  const errors: string[] = [];
  await signIn(page);
  // errors are collected from here on: the session probe before sign-in is a legitimate 401
  page.on("pageerror", (e) => errors.push(String(e)));
  page.on("console", (m) => { if (m.type() === "error") errors.push(m.text()); });
  await expect(page.locator("#map canvas")).toBeVisible({ timeout: 30_000 });
  await page.waitForFunction(() => !!(window as any).__map?.getSource("ops-traffic"), null, { timeout: 30_000 });
  return errors;
}
const src = (page: Page, id: string) => page.evaluate((i) => (window as any).__map.getSource(i).serialize().data.features.length, id);
const api = async (page: Page, path: string) => (await page.request.get(path)).json();

/** The simulator can be in a lull with nothing planned: the test unit then plans one flight so there is a route to look at. */
async function needFlight(page: Page) {
  const ops = await operatorApi();
  const have = (await (await ops.get("/api/ops/routes")).json()).length;
  if (!have) helper = await planFlightFor();
  await ops.dispose();
  if (!have) await page.waitForTimeout(3000);
}

test("[14d] /ops: sidebar lists every active route (callsigns), all aircraft by source on the map, conflicts, attribution", async ({ page }) => {
  await needFlight(page);
  const errors = await open(page);
  await expect(page.locator("#ind-live")).toHaveText("Live", { timeout: 20_000 });
  const routes = await api(page, "/api/ops/routes");
  const state = (await api(page, "/api/state")).aircraft;
  const adsb = await api(page, "/api/adsb");
  expect(routes.length).toBeGreaterThan(0);
  await expect(page.locator(".fl-row")).toHaveCount(routes.length, { timeout: 20_000 });
  for (const r of routes) {
    await expect(page.locator(`.fl-row[data-flight="${r.flight_id}"] .cs`)).toHaveText(r.callsign ?? r.aircraft_id);
    await expect(page.locator(`.fl-row[data-flight="${r.flight_id}"] .atc-pill`)).toBeVisible();
  }
  expect(await src(page, "ops-route"), "other routes stay hidden until a flight is picked").toBe(0);
  await expect.poll(async () => Math.abs((await src(page, "ops-traffic")) - (state.length + adsb.aircraft.length)), { timeout: 20_000 }).toBeLessThanOrEqual(3);
  const sources = await page.evaluate(() => { const c: Record<string, number> = {}; for (const f of (window as any).__map.getSource("ops-traffic").serialize().data.features) c[f.properties.src] = (c[f.properties.src] ?? 0) + 1; return c; });
  await expect(page.locator(".attribution")).toContainText("adsb.lol");
  await page.waitForTimeout(2500);
  await expectPlainText(page, "Ops overview");
  await page.screenshot({ path: `${SHOT}/ops-01-overview.png` });
  test.info().annotations.push({ type: "ops", description: `${routes.length} sidebar rows; markers by source ${JSON.stringify(sources)}; ADS-B feed ${adsb.feed.state} (${adsb.aircraft.length} aircraft)` });
  expect(errors.filter((e) => !/404|basemap/.test(e))).toEqual([]);
});

test("[14e] pick a flight: route, ATC card, ETA windows, what-if 'suggest by radio'; nothing is sent", async ({ page }) => {
  await needFlight(page);
  await open(page);
  await expect(page.locator(".fl-row").first()).toBeVisible({ timeout: 20_000 });
  // the picked flight only: the simulator keeps replacing and ending its own flights while the test runs
  const pickedId = await page.locator(".fl-row").first().getAttribute("data-flight");
  const mine = async () => JSON.stringify((await api(page, "/api/flights")).filter((f: any) => f.flight_id === pickedId).map((f: any) => [f.flight_id, f.route_id, f.path]));
  const before = await mine();
  const writes: string[] = [];
  page.on("request", (r) => { if (r.method() !== "GET") writes.push(`${r.method()} ${new URL(r.url()).pathname}`); });
  await page.locator(".fl-row").first().click();
  // a pick opens the flight popover (with the AI's two-sentence overview when there is one); its Details opens the detail
  await expect(page.locator("#flight-pop")).toBeVisible();
  await expect(page.locator("#pop-route")).toBeVisible();
  await expectPlainText(page, "the Ops flight popover");
  await page.click("#pop-details");
  await expect(page.locator(".dd-title")).toBeVisible();
  await expect(page.locator("#atc-card")).toBeVisible();
  await expect.poll(() => src(page, "ops-route")).toBe(1);
  await expect(page.locator("#whatif")).toContainText("Nothing here is sent to the aircraft", { timeout: 30_000 });
  // the panel is redrawn on each poll, which can close the fold: open it again until a row shows
  await expect(async () => {
    await page.locator("#eta-fold").evaluate((d) => { (d as HTMLDetailsElement).open = true; });
    await expect(page.locator("#eta-table tbody tr").first()).toBeVisible({ timeout: 1500 });
  }).toPass({ timeout: 20_000 });
  const alt = page.locator("#whatif .alt").first();
  if (await alt.count()) { await alt.click(); await expect.poll(() => src(page, "ops-whatif")).toBe(1); }
  await page.waitForTimeout(1500);
  await expectPlainText(page, "Ops flight detail and what-if");
  await page.screenshot({ path: `${SHOT}/ops-02-detail-whatif.png` });
  expect(await mine(), "the what-if left the picked flight's route alone").toBe(before);
  expect(writes, "viewing a what-if must not write anything").toEqual([]);
  // the flight may already have ended in the simulator, which closes the detail by itself
  if (await page.locator("#fl-back").isVisible()) await page.locator("#fl-back").evaluate((b) => (b as HTMLButtonElement).click());
  await expect.poll(() => src(page, "ops-route"), { timeout: 20_000 }).toBe(0);
});

test("[14f] bell: alerts acknowledged by the signed-in operator; status dot: fleet and system health; gear: sign out", async ({ page }) => {
  await open(page);
  await page.click("#bell-btn");
  await expect(page.locator("#alert-panel")).toBeVisible();
  const ack = page.locator("[data-ack]").first();
  let acked = "no unacknowledged alert to acknowledge";
  if (await ack.count()) {
    const id = await ack.getAttribute("data-ack");
    await ack.click();
    await page.locator("#alerts-open").uncheck({ force: true, timeout: 20_000 });
    await expect(page.locator(`[data-alert="${id}"]`)).toContainText("acknowledged by", { timeout: 20_000 });
    acked = `alert ${id} acknowledged in the UI`;
  }
  await expectPlainText(page, "Ops alerts panel");
  await page.screenshot({ path: `${SHOT}/ops-03-bell.png` });
  await page.keyboard.press("Escape");
  await page.click("#status-btn");
  await expect(page.locator("#fleet-table")).toBeVisible();
  await page.getByRole("tab", { name: /^System/ }).click();
  await expect(page.locator("#watchdog-table tbody tr")).toHaveCount(6);
  await expect(page.locator("#adsb-state")).toBeVisible();
  await expect(page.locator("#forecast-state")).toBeVisible();
  await expectPlainText(page, "Ops status panel");
  await page.screenshot({ path: `${SHOT}/ops-04-status.png` });
  await page.keyboard.press("Escape");
  await page.click("#gear-btn");
  await page.click("#logout");
  await expect(page).toHaveURL(/\/login/);
  const after = await page.request.get("/api/ops/routes");
  expect(after.status(), "after sign out the operator API is closed again").toBe(401);
  test.info().annotations.push({ type: "bell/status/logout", description: `${acked}; signed out -> /login, /api/ops/routes 401` });
});
