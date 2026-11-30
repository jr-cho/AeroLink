/**
 * The workflow end to end (docs/.work workflow steps 3-8): a pilot on a phone picks a Class B destination, ATC sees the
 * route on /ops needing clearance, marks it cleared, the pilot's screen shows "Cleared by ATC", the pilot ends the
 * flight and it leaves the ATC sidebar. Two browsers: an iPhone (no login) and a desktop signed in as the operator.
 */
import { devices, expect, test } from "@playwright/test";
import { CALLSIGN, OPS_PASS, OPS_USER, SHOT, UNIT, dismissNotice, toIdleScreen, endFlight, dismissOpsNotice, expectPlainText, provision, startUnit, type FakeUnit } from "./helpers.ts";

let unit: FakeUnit | undefined;
test.afterEach(() => { unit?.kill(); unit = undefined; });

test("[8e] pilot picks Parramore (Class B) -> ATC marks cleared -> pilot shows 'Ops noted: ATC clearance obtained' -> pilot End -> flight leaves /ops", async ({ browser }) => {
  test.setTimeout(240_000);
  const base = process.env.E2E_BASE ?? "https://localhost";
  const code = provision("passenger");
  unit = startUnit();
  const phoneCtx = await browser.newContext({ ...devices["iPhone 15"], ignoreHTTPSErrors: true, baseURL: base });
  const opsCtx = await browser.newContext({ viewport: { width: 1440, height: 900 }, ignoreHTTPSErrors: true, baseURL: base });
  try {
    // --- the pilot
    const phone = await phoneCtx.newPage();
    await phone.goto(`/device/${UNIT}?code=${code}`);
    await toIdleScreen(phone);
    await dismissNotice(phone);
    await expect(phone.locator("#dest-search")).toBeEnabled({ timeout: 30_000 });
    await phone.click("#dest-search");
    await phone.fill("#dest-search", "Parramore");
    await phone.locator(".dest-row").first().click();
    await expect(phone.locator(".route-card").first()).toBeVisible({ timeout: 30_000 });
    await expect(phone.locator(".route-card .atc-pill").first()).toContainText("Clearance needed", { timeout: 20_000 });
    await phone.waitForTimeout(1200);
    await expectPlainText(phone, "the pilot route options");
    await phone.screenshot({ path: `${SHOT}/atc-01-pilot-options-clearance-needed.png` });
    await phone.locator("[data-go]").first().click();
    await expect(phone.locator("#flight-chip")).toBeVisible({ timeout: 20_000 });
    await expect(phone.locator(".atc-pill[data-status='pending']").first()).toContainText("Clearance needed");

    // --- ATC: the route appears with the requirement pill
    const ops = await opsCtx.newPage();
    await ops.goto("/ops");
    await expect(ops).toHaveURL(/\/login/);
    await ops.fill("#username", OPS_USER);
    await ops.fill("#password", OPS_PASS);
    await ops.click("#signin");
    await expect(ops).toHaveURL(/\/ops$/, { timeout: 30_000 });
    await dismissOpsNotice(ops);
    const row = ops.locator(".fl-row", { has: ops.locator(".cs", { hasText: CALLSIGN }) });
    await expect(row).toBeVisible({ timeout: 30_000 });
    await expect(row.locator(".atc-pill")).toHaveText("Clearance needed");
    await expect(ops.locator("#needs-badge")).toContainText("need action");
    await expectPlainText(ops, "Ops with a flight needing clearance");
    await ops.screenshot({ path: `${SHOT}/atc-02-ops-needs-clearance.png` });
    await row.click();
    await ops.click("#pop-details"); // the popover's Details opens the flight detail
    await expect(ops.locator("#mark-btn")).toHaveText("Mark cleared");
    await ops.click("#mark-btn");
    await expect(ops.locator("#atc-card .atc-pill")).toContainText("Ops marked cleared");
    await expect(ops.locator("#marked-by")).toContainText("Marked cleared by");
    await ops.waitForTimeout(1000);
    await ops.screenshot({ path: `${SHOT}/atc-03-ops-cleared.png` });

    // --- the pilot sees it over the WebSocket
    await expect(phone.locator(".atc-pill[data-status='done']").first()).toContainText("Ops noted: ATC clearance obtained", { timeout: 15_000 });
    await expectPlainText(phone, "the pilot screen after Cleared by ATC");
    await phone.screenshot({ path: `${SHOT}/atc-04-pilot-cleared.png` });

    // --- the pilot ends the flight (arm, confirm); it leaves the ATC sidebar
    await ops.click("#fl-back");
    await expect(row).toBeVisible();
    await endFlight(phone);
    await expect(row).toHaveCount(0, { timeout: 20_000 });
    await ops.screenshot({ path: `${SHOT}/atc-05-ops-after-end.png` });
    test.info().annotations.push({ type: "workflow", description: "Class B route: pill 'Clearance needed' on /ops and on the pilot screen; ATC 'Mark cleared' -> pilot 'Cleared by ATC' (WebSocket); pilot End -> flight left the /ops sidebar" });
  } finally {
    await phoneCtx.close();
    await opsCtx.close();
  }
});
