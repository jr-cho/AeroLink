/**
 * The AI features on the real stack (U4, PLAN section 4 step 4): the one-time disclaimer and its recorded acknowledgement
 * (version 2026-11-27), the Ops AI overview, and the pilot's ADS-B traffic (plain grey chevrons and a neutral "close"
 * highlight when the feed is ok, "Traffic data unavailable" when it is not). Every page here is also scanned for symbols (U5).
 */
import { devices, expect, test, type Browser, type Page } from "@playwright/test";
import { DISCLAIMER_VERSION, OPS_PASS, OPS_USER, SHOT, UNIT, expectPlainText, toIdleScreen, operatorApi, planFlightFor, provision, psql, startUnit, type FakeUnit } from "./helpers.ts";

let unit: FakeUnit | undefined;
let helper: Awaited<ReturnType<typeof planFlightFor>> | undefined;
test.afterEach(async () => { unit?.kill(); unit = undefined; await helper?.end(); helper?.unit.kill(); helper = undefined; });

/** An iPhone-sized page (no dashboard login: the pilot paths are open). */
async function phone(browser: Browser) {
  const { defaultBrowserType: _ignored, ...iphone } = devices["iPhone 15"];
  const ctx = await browser.newContext({ ...iphone, ignoreHTTPSErrors: true, baseURL: process.env.E2E_BASE ?? "https://localhost" });
  return { ctx, page: await ctx.newPage() };
}

async function pairPhone(page: Page) {
  const code = provision("passenger");
  const res = await page.goto(`/device/${UNIT}?code=${code}`);
  expect(res?.status(), "pilot page loads without a basic-auth prompt").toBe(200);
  await toIdleScreen(page);
}

test.describe("pilot (phone)", () => {
  test("[17a] pilot disclaimer: shown after pairing, acknowledged once with the current version, not shown again", async ({ browser }) => {
    const { ctx, page } = await phone(browser);
    try {
    psql(`delete from events where kind='ai_ack' and aircraft_id='${UNIT}'`);
    unit = startUnit();
    await pairPhone(page);
    await expect(page.locator("#ai-notice")).toBeVisible({ timeout: 20_000 });
    await expect(page.locator("#ai-notice-text")).toContainText("AeroLink is a prototype and is advisory only");
    await expect(page.locator("#ai-notice-text")).toContainText("Ops reroute");
    await expect(page.locator("#ai-notice-title")).toContainText("About AeroLink AI");
    await expectPlainText(page, "the pilot disclaimer");
    await page.screenshot({ path: `${SHOT}/ai-01-pilot-disclaimer.png` });
    expect(psql(`select count(*) from events where kind='ai_ack' and aircraft_id='${UNIT}'`), "nothing is recorded before the tap").toBe("0");
    await page.click("#ai-ok");
    await expect(page.locator("#ai-notice")).toHaveCount(0);
    await expect.poll(() => psql(`select detail->>'version' from events where kind='ai_ack' and aircraft_id='${UNIT}' order by id desc limit 1`), { timeout: 10_000 }).toBe(DISCLAIMER_VERSION);
    expect(psql(`select count(*) from events where kind='ai_ack' and aircraft_id='${UNIT}'`)).toBe("1");
    const dev = await (await page.request.get(`/api/devices/${UNIT}`)).json();
    expect(dev.ai_ack_version).toBe(DISCLAIMER_VERSION);
    // once: a reload (same paired session) shows the screen, not the notice, and records nothing more
    await page.reload();
    await expect(page.locator("#type-badge")).toBeVisible({ timeout: 30_000 });
    await expect(page.locator("#dest-search")).toBeEnabled({ timeout: 30_000 });
    await page.waitForTimeout(2500);
    await expect(page.locator("#ai-notice")).toHaveCount(0);
    expect(psql(`select count(*) from events where kind='ai_ack' and aircraft_id='${UNIT}'`)).toBe("1");
    await expectPlainText(page, "the pilot home screen");
    // the same screen's "How the AI works" sheet
    await page.click("#status-btn");
    await expectPlainText(page, "the pilot unit status sheet");
    await page.click("#ai-how");
    await expect(page.locator("#ai-sheet")).toBeVisible();
    await expectPlainText(page, "the pilot AI sheet");
    await page.screenshot({ path: `${SHOT}/ai-02-pilot-ai-sheet.png` });
    test.info().annotations.push({ type: "disclaimer", description: `pilot notice shown once; ack recorded with version ${DISCLAIMER_VERSION}; no second notice after a reload` });
    } finally { await ctx.close(); }
  });

  test("[17c] pilot ADS-B traffic: grey chevrons and a neutral close highlight when the feed is ok, 'Traffic data unavailable' when not", async ({ browser }) => {
    const { ctx, page } = await phone(browser);
    try {
    unit = startUnit();
    await pairPhone(page);
    if (await page.locator("#ai-ok").isVisible().catch(() => false)) await page.click("#ai-ok");
    await expect(page.locator("#dest-search")).toBeEnabled({ timeout: 30_000 });
    await expect.poll(() => page.evaluate(() => !!(window as any).__pilot?.app?.fix && !!(window as any).__pilot.app.map?.getSource("adsb")), { timeout: 30_000 }).toBe(true);
    await page.waitForTimeout(3000);
    const feed = (await (await page.request.get("/api/devices/" + UNIT)).json()).adsb_state as string;
    await page.click("#status-btn");
    const row = page.locator("#st-adsb");
    await expect(row.locator("xpath=..")).toContainText("Internet ADS-B, delayed and advisory");
    const map = () => page.evaluate(() => {
      const m = (window as any).__pilot.app.map;
      return {
        features: m.getSource("adsb").serialize().data.features.map((f: any) => ({ label: f.properties.label, close: f.properties.close })),
        chevron: !!m.getLayer("adsb-chevron"), halo: !!m.getLayer("adsb-halo"),
        haloColor: m.getPaintProperty("adsb-halo", "circle-color"), haloStroke: m.getPaintProperty("adsb-halo", "circle-stroke-color"),
      };
    });
    const g = await map();
    expect(g.chevron && g.halo, "the chevron layer and the close highlight exist").toBe(true);
    // neutral grey: never amber or red (A-07, B-04)
    for (const c of [g.haloColor, g.haloStroke]) expect(["#5f6368", "#e8eaed"], `halo colour ${c}`).toContain(c);
    if (feed === "ok") {
      await expect(row).toContainText(/Updated \d+ s ago\./, { timeout: 20_000 });
      for (const f of g.features) {
        if (f.close) expect(f.label, "a highlighted aircraft carries the word close").toMatch(/^close, /);
        else expect(f.label, "only a highlighted aircraft says close").not.toMatch(/close/);
        expect(f.label).not.toMatch(/[+\-]\d/);
      }
    } else {
      await expect(row).toContainText("Traffic data unavailable");
      expect(g.features.length, "no aircraft are drawn as current when the feed is not ok").toBe(0);
    }
    await expectPlainText(page, "the pilot status sheet with ADS-B");
    await page.screenshot({ path: `${SHOT}/ai-03-pilot-adsb-${feed}.png` });
    test.info().annotations.push({ type: "adsb", description: `feed ${feed}; ${g.features.length} chevrons drawn, ${g.features.filter((f: any) => f.close).length} highlighted close` });
    } finally { await ctx.close(); }
  });
});

test("[17b] Ops: disclaimer acknowledged once under the operator's name, AI overview loads (or falls back to the template) with no errors", async ({ page }) => {
  psql(`delete from events where kind='ai_ack' and acked_by='${OPS_USER}'`);
  const ops = await operatorApi();
  const have = (await (await ops.get("/api/ops/routes")).json()).length;
  if (!have) helper = await planFlightFor();
  await ops.dispose();
  const errors: string[] = [];
  await page.goto("/ops");
  await expect(page).toHaveURL(/\/login/);
  await page.fill("#username", OPS_USER);
  await page.fill("#password", OPS_PASS);
  await page.click("#signin");
  await expect(page).toHaveURL(/\/ops$/, { timeout: 30_000 });
  page.on("pageerror", (e) => errors.push(String(e)));
  page.on("console", (m) => { if (m.type() === "error") errors.push(m.text()); });
  await expect(page.locator("#ai-ack")).toBeVisible({ timeout: 30_000 });
  await expect(page.locator("#ai-ack-text")).toContainText("AeroLink is a prototype and is advisory only");
  await expectPlainText(page, "the Ops disclaimer");
  await page.screenshot({ path: `${SHOT}/ai-04-ops-disclaimer.png` });
  await page.click("#ai-ack-btn");
  await expect(page.locator("#ai-ack")).toBeHidden();
  await expect.poll(() => psql(`select detail->>'version' from events where kind='ai_ack' and acked_by='${OPS_USER}' order by id desc limit 1`), { timeout: 10_000 }).toBe(DISCLAIMER_VERSION);
  // once: after a reload the dialog stays away
  await page.reload();
  await expect(page.locator("#map canvas")).toBeVisible({ timeout: 30_000 });
  await page.waitForTimeout(2500);
  await expect(page.locator("#ai-ack")).toBeHidden();
  expect(psql(`select count(*) from events where kind='ai_ack' and acked_by='${OPS_USER}'`)).toBe("1");
  // the AI overview card: from the language model or the template, never an error
  const card = page.locator("#ai-overview");
  await expect(card).toBeVisible({ timeout: 30_000 });
  await expect(page.locator("#ov-list li").first()).toBeVisible({ timeout: 30_000 });
  const ov = await (await page.request.get("/api/ops/overview")).json();
  expect(["llm", "template"], "the overview says where its words came from").toContain(ov.source);
  expect(ov.bullets.length).toBeGreaterThan(0);
  await expect(card).toContainText("Written from the forecast. Numbers are checked against it; wording is not. Verify before acting.");
  await expect(page.locator("#ai-footer")).toContainText("AI-assisted predictions. Verify before acting. Ops is not ATC.");
  await expectPlainText(page, "Ops with the AI overview");
  await page.screenshot({ path: `${SHOT}/ai-05-ops-overview.png` });
  test.info().annotations.push({ type: "overview", description: `source ${ov.source}, ${ov.bullets.length} bullets; operator ack recorded once with version ${DISCLAIMER_VERSION}` });
  expect(errors.filter((e) => !/404|basemap/.test(e))).toEqual([]);
});
