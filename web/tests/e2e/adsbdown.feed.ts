/**
 * Run by scripts/e2e_check.py (check 13b) while the backend's ADS-B feed is pointed at an unreachable address: the pilot
 * screen must say "Traffic data unavailable" and draw no aircraft as current, and must never say "None nearby".
 * Not part of the normal run (its own config, playwright.adsbdown.config.ts).
 */
import { devices, expect, test } from "@playwright/test";
import { SHOT, UNIT, dismissNotice, toIdleScreen, expectPlainText, provision, startUnit, type FakeUnit } from "./helpers.ts";

let unit: FakeUnit | undefined;
test.afterEach(() => { unit?.kill(); unit = undefined; });

test("[13c] feed down: the pilot screen says 'Traffic data unavailable', draws no aircraft and never 'None nearby'", async ({ browser }) => {
  const { defaultBrowserType: _ignored, ...iphone } = devices["iPhone 15"];
  const ctx = await browser.newContext({ ...iphone, ignoreHTTPSErrors: true, baseURL: process.env.E2E_BASE ?? "https://localhost" });
  const page = await ctx.newPage();
  try {
    unit = startUnit();
    await page.goto(`/device/${UNIT}?code=${provision("passenger")}`);
    await toIdleScreen(page);
    await dismissNotice(page);
    await expect(page.locator("#dest-search")).toBeEnabled({ timeout: 30_000 });
    await expect.poll(() => page.evaluate(() => !!(window as any).__pilot?.app?.fix), { timeout: 30_000 }).toBe(true);
    const dev = await (await page.request.get(`/api/devices/${UNIT}`)).json();
    expect(dev.adsb_state, "the backend reports the feed as not ok").not.toBe("ok");
    await page.click("#status-btn");
    await expect(page.locator("#st-adsb")).toContainText("Traffic data unavailable", { timeout: 20_000 });
    expect(await page.evaluate(() => (window as any).__pilot.app.map.getSource("adsb").serialize().data.features.length)).toBe(0);
    await expect(page.locator("body")).not.toContainText("None nearby");
    await expectPlainText(page, "the pilot status sheet with the feed down");
    await page.screenshot({ path: `${SHOT}/ai-06-pilot-adsb-down.png` });
    test.info().annotations.push({ type: "adsb", description: `feed state ${dev.adsb_state}: "Traffic data unavailable", 0 aircraft drawn` });
  } finally { await ctx.close(); }
});
