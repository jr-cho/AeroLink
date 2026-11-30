/**
 * The real pilot flow (PLAN E6.8 acceptance, E7 item 8 and 11): provision a unit with the devices CLI, run the
 * firmware stand-in (scripts/fake_unit.py) over MQTT/TLS on 8883, drive an iPhone-sized browser with no dashboard login.
 */
import { request, expect, test, type Page } from "@playwright/test";
import { CALLSIGN, OPS_PASS, OPS_USER, PASS, SHOT, UNIT, USER, dismissNotice, toIdleScreen, endFlight, expectPlainText, provision, sleep, startUnit, type FakeUnit } from "./helpers.ts";

let unit: FakeUnit | undefined;
test.afterEach(() => { unit?.kill(); unit = undefined; });

async function openPaired(page: Page, vehicle: "passenger" | "medical" = "passenger") {
  const code = provision(vehicle);
  const res = await page.goto(`/device/${UNIT}?code=${code}`);
  expect(res?.status(), "pilot page loads without a basic-auth prompt").toBe(200);
  await toIdleScreen(page);
  expect(new URL(page.url()).search, "the pairing code is removed from the address bar").toBe("");
  await dismissNotice(page);
}
/** Basic-auth context that is also signed in as an ATC operator (G2): /api/ops/* needs the session cookie. */
const admin = async () => {
  const ctx = await request.newContext({ baseURL: process.env.E2E_BASE ?? "https://localhost", ignoreHTTPSErrors: true, httpCredentials: { username: USER, password: PASS } });
  const r = await ctx.post("/api/auth/login", { data: { username: OPS_USER, password: OPS_PASS } });
  if (!r.ok()) throw new Error(`operator login failed: ${r.status()}`);
  return ctx;
};

test("[8b] unit killed -> 'Unit not connected' <= 5 s and routing blocked; restart -> back online", async ({ page }) => {
  unit = startUnit();
  await openPaired(page);
  await expect(page.locator("#dest-search")).toBeEnabled({ timeout: 30_000 });
  const t0 = Date.now();
  unit.kill();
  await expect(page.locator("#offline")).toBeVisible({ timeout: 15_000 });
  const lag = (Date.now() - t0) / 1000;
  await expect(page.locator("#offline")).toContainText("Unit not connected");
  await expect(page.locator("#dest-search")).toBeDisabled();
  const blocked = await page.request.post(`/api/devices/${UNIT}/route-request`, { data: { destination: "ev-orl" } });
  expect(blocked.status(), "routing is blocked server-side too").toBe(409);
  await expectPlainText(page, "the pilot offline banner");
  await page.screenshot({ path: `${SHOT}/pilot-05-offline.png` });
  test.info().annotations.push({ type: "offline lag", description: `${lag.toFixed(1)} s from kill to the banner` });
  expect(lag).toBeLessThanOrEqual(5.5);
  unit = startUnit();
  await expect(page.locator("#offline")).toBeHidden({ timeout: 30_000 });
  await expect(page.locator("#dest-search")).toBeEnabled({ timeout: 10_000 });
  await page.screenshot({ path: `${SHOT}/pilot-06-back-online.png` });
});

test("[11b] unit goes silent without disconnecting -> 'Unit not connected' <= 5 s on the pilot screen", async ({ page }) => {
  unit = startUnit(["--silent-after", "20"]);
  await openPaired(page);
  await expect(page.locator("#dest-search")).toBeEnabled({ timeout: 30_000 });
  await expect.poll(() => unit!.when(/going silent/) ?? 0, { timeout: 40_000 }).toBeGreaterThan(0);
  const t0 = unit.when(/going silent/)!;
  await expect(page.locator("#offline")).toBeVisible({ timeout: 15_000 });
  const lag = (Date.now() - t0) / 1000;
  expect(unit.proc.exitCode, "the unit never disconnected").toBeNull();
  test.info().annotations.push({ type: "silent lag", description: `${lag.toFixed(1)} s from the unit's last message to the banner` });
  expect(lag).toBeLessThanOrEqual(5.5);
  await page.screenshot({ path: `${SHOT}/pilot-07-silent.png` });
});

test("[8c] demo unit type change (passenger -> medical) updates the badge and destination list <= 2 s", async ({ page }) => {
  unit = startUnit(["--toggle-after", "25"]);
  await openPaired(page);
  await expect(page.locator("#dest-search")).toBeEnabled({ timeout: 30_000 });
  const names = async () => { await page.click("#dest-search"); await expect(page.locator(".dest-row").first()).toBeVisible(); return page.locator(".dest-name").allTextContents(); };
  const before = await names();
  await page.screenshot({ path: `${SHOT}/pilot-08-destinations-passenger.png` });
  await expect.poll(() => unit!.when(/type -> medical/) ?? 0, { timeout: 40_000 }).toBeGreaterThan(0);
  const t0 = unit.when(/type -> medical/)!;
  await expect(page.locator("#type-badge")).toHaveText(/Medical/, { timeout: 10_000 });
  const tBadge = (Date.now() - t0) / 1000;
  if (!(await page.locator(".dest-row").first().isVisible())) await page.click("#dest-search");
  await expect.poll(async () => (await page.locator(".dest-name").allTextContents()).join("|") !== before.join("|"), { timeout: 10_000 }).toBe(true);
  const tList = (Date.now() - t0) / 1000;
  const after = await page.locator(".dest-name").allTextContents();
  await page.screenshot({ path: `${SHOT}/pilot-09-destinations-medical.png` });
  test.info().annotations.push({ type: "type change", description: `badge ${tBadge.toFixed(1)} s, destination list ${tList.toFixed(1)} s; ${before.length} -> ${after.length} destinations` });
  expect(tBadge).toBeLessThanOrEqual(2.5);
  expect(tList).toBeLessThanOrEqual(2.5);
  expect(after.join("|")).toContain("Hospital");
});

test("[8d] the screen cannot set the vehicle type", async ({ page }) => {
  unit = startUnit();
  await openPaired(page, "passenger");
  await expect(page.locator("#dest-search")).toBeEnabled({ timeout: 30_000 });
  // a passenger unit asking for a hospital pad while claiming to be medical: the registered type wins
  const r = await page.request.post(`/api/devices/${UNIT}/route-request`, { data: { destination: "hp-61fl", vehicle_type: "medical" } });
  const body = r.status() < 500 ? await r.json().catch(() => ({})) : {};
  const routes = body.routes ?? [];
  const dev = await (await page.request.get(`/api/devices/${UNIT}`)).json();
  const patch = await page.request.patch(`/api/devices/${UNIT}`, { data: { vehicle_type: "medical" } });
  test.info().annotations.push({ type: "claim", description: `route-request with vehicle_type=medical -> HTTP ${r.status()} routes ${routes.length}; PATCH -> ${patch.status()}; device type stays ${dev.vehicle_type}` });
  expect(dev.vehicle_type).toBe("passenger");
  expect(routes.length, "a passenger unit gets no route to a hospital pad however the request is worded").toBe(0);
  expect([404, 405, 422]).toContain(patch.status());
  await sleep(100);
});

// Last on purpose: it leaves a flight behind, and the pilot screen shows navigation (no "Where to?") while one is running.
test("[8a] pair from the QR link, Where to?, options, Go -> planned; ATC sees the route on /ops data", async ({ page }) => {
  unit = startUnit();
  await openPaired(page);
  await expect(page.locator("#type-badge")).toHaveText("Passenger eVTOL");
  await expect(page.locator("#link")).toHaveText("Live", { timeout: 20_000 });
  await expect(page.locator("#dest-search")).toBeEnabled({ timeout: 30_000 });
  await page.waitForTimeout(2500);
  await expectPlainText(page, "the pilot home screen");
  await page.screenshot({ path: `${SHOT}/pilot-01-home.png` });
  await page.click("#dest-search");
  await page.fill("#dest-search", "Orlando");
  await expect(page.locator(".dest-row").first()).toBeVisible();
  await page.screenshot({ path: `${SHOT}/pilot-02-where.png` });
  await page.locator(".dest-row").first().click();
  await expect(page.locator(".route-card").first()).toBeVisible({ timeout: 30_000 });
  await expect(page.locator(".route-card").first()).toContainText("Arrive");
  await page.waitForTimeout(1500);
  await expectPlainText(page, "the pilot route options");
  await page.screenshot({ path: `${SHOT}/pilot-03-options.png` });
  await page.locator("[data-go]").first().click();
  // the unit is already flying (its own track), so by now the chip may read Active or Off route as well
  await expect(page.locator("#flight-chip")).toHaveText(/^(Planned|Active|Off route)$/, { timeout: 20_000 });
  const dev = await (await page.request.get(`/api/devices/${UNIT}`)).json();
  expect(["planned", "active", "off_route"]).toContain(dev.current_flight?.status); // the unit is flying, so it may already be active
  await page.waitForTimeout(1500);
  await expectPlainText(page, "the pilot screen with a planned flight");
  await page.screenshot({ path: `${SHOT}/pilot-04-planned.png` });
  // workflow step 6/7: the route is visible to ATC with the other routes
  const a = await admin();
  const routes = await (await a.get("/api/ops/routes")).json();
  const mine = routes.find((r: any) => r.aircraft_id === UNIT);
  expect(mine, "the pilot's route appears in the ATC routes").toBeTruthy();
  expect(["planned", "active", "off_route"]).toContain(mine.status);
  expect(routes.length).toBeGreaterThan(1);
  const what = await a.get(`/api/ops/whatif/${mine.flight_id}`);
  expect(what.status()).toBe(200);
  expect(mine.callsign, "the unit's callsign is shown to ATC").toBe(CALLSIGN);
  // the pilot ends the flight (two taps: arm, confirm): it disappears from the ATC routes
  await endFlight(page);
  await expect.poll(async () => (await (await a.get("/api/ops/routes")).json()).some((r: any) => r.aircraft_id === UNIT), { timeout: 15_000 }).toBe(false);
  const dev2 = await (await page.request.get(`/api/devices/${UNIT}`)).json();
  expect(dev2.current_flight?.status ?? "ended").toBe("ended");
  await a.dispose();
  test.info().annotations.push({ type: "atc", description: `ATC saw ${routes.length} routes incl. ${UNIT} (${mine.callsign}) ${mine.path.join(">")}; after End it left /api/ops/routes` });
});
