import { expect, test, type Page } from "@playwright/test";
import { DISCLAIMER_VERSION } from "./mock/shapes.ts";
import { mapReady, mapSettled, noHorizontalScroll, openPilot, openWhy, pairUrl, pickDestination, requestOrlando } from "./pilot-helpers.ts";
import { agreeingOption, PILOT_SHOTS, setupPilot } from "./pilot-mock.ts";

const BANNER = "Prototype · advisory only · not certified · not for flight · not ATC";

/** No sideways scroll, the disclaimer line in view, then a screenshot of the viewport. */
async function shoot(page: Page, name: string, project: string) {
  expect(await noHorizontalScroll(page), `no horizontal page scroll (${name})`).toBeLessThanOrEqual(0);
  await expect(page.getByTestId("disclaimer-line")).toHaveText(BANNER);
  await expect(page.getByTestId("disclaimer-line")).toBeInViewport();
  await page.screenshot({ path: `${PILOT_SHOTS}/${name}-${project}.png`, fullPage: false });
}

test("pairing page: camera area and manual entry fit", async ({ page }, info) => {
  await page.addInitScript(`navigator.mediaDevices.getUserMedia = async () => { throw new DOMException("no", "NotFoundError"); };`);
  await setupPilot(page);
  await page.goto("/pilot/pair");
  await expect(page.getByRole("button", { name: "Pair", exact: true })).toBeVisible();
  await shoot(page, "pair-page", info.project.name);
});

test("deep link error page fits", async ({ page }, info) => {
  await setupPilot(page);
  await page.goto(pairUrl("WRONGCODE9"));
  await expect(page.getByTestId("pair-error")).toBeVisible();
  await shoot(page, "pair-error", info.project.name);
});

test("disclaimer modal on first pairing fits", async ({ page }, info) => {
  await setupPilot(page, { basemap: true });
  await page.goto(pairUrl());
  await expect(page.getByTestId("disclaimer-modal")).toBeVisible();
  const box = await page.getByTestId("disclaimer-modal").boundingBox();
  expect(box!.x).toBeGreaterThanOrEqual(0);
  expect(box!.x + box!.width).toBeLessThanOrEqual(page.viewportSize()!.width);
  await page.screenshot({ path: `${PILOT_SHOTS}/disclaimer-modal-${info.project.name}.png` });
});

test("request, options with compare, flight and result card at this width", async ({ page }, info) => {
  test.setTimeout(180_000); // five screenshots, each after the software-GL map has settled (guidance is a pitched 3D map: slow under parallel load)
  const m = await openPilot(page, { basemap: true });
  await mapReady(page);
  await expect(page.getByRole("button", { name: "Settings" })).toBeInViewport();
  await expect(page.getByRole("button", { name: "AI", exact: true })).toBeInViewport();
  await shoot(page, "request", info.project.name);

  await requestOrlando(page);
  await page.getByRole("button", { name: "Go", exact: true }).scrollIntoViewIfNeeded();
  await expect(page.getByRole("button", { name: "Go", exact: true })).toBeInViewport();
  await page.evaluate(() => window.scrollTo(0, 0));
  await mapSettled(page, true);
  await shoot(page, "options-map", info.project.name);
  await page.getByRole("button", { name: "Go", exact: true }).scrollIntoViewIfNeeded();
  await shoot(page, "options", info.project.name);
  await openWhy(page);
  await page.getByTestId("explanation").scrollIntoViewIfNeeded();
  // the map is full screen behind the floating card, so the routes stay in view while the comparison is read
  await expect(page.getByTestId("map")).toBeInViewport({ ratio: 0.9 });
  await mapSettled(page, true);
  await shoot(page, "compare", info.project.name);
  await page.getByRole("button", { name: "Back to the route options" }).click();

  await page.getByRole("button", { name: "Go", exact: true }).click();
  await expect(page.getByTestId("flight-panel")).toBeVisible();
  await mapSettled(page, true);
  await shoot(page, "flight", info.project.name);

  m.land(true);
  await expect(page.getByTestId("result-card")).toBeVisible();
  await mapSettled(page, false);
  await shoot(page, "result-card", info.project.name);
});

test("the AI agrees with the shortest path screen fits", async ({ page }, info) => {
  const m = await openPilot(page, { basemap: true });
  m.routeOptions = agreeingOption;
  await requestOrlando(page);
  await expect(page.getByTestId("agree").first()).toBeVisible();
  await shoot(page, "agrees", info.project.name);
});

test("the degraded notice and an inline error fit", async ({ page }, info) => {
  const m = await openPilot(page, { basemap: true, ackVersion: DISCLAIMER_VERSION });
  m.routeOver = { degraded: true, forecaster: "cv" };
  await requestOrlando(page);
  await expect(page.getByTestId("degraded")).toBeVisible();
  await shoot(page, "degraded", info.project.name);
  m.routeFail = { status: 500, body: { detail: { error: "internal", message: "x" } } };
  await page.getByRole("button", { name: "Back to destinations" }).click();
  await pickDestination(page, "Orlando Executive Airport");
  await expect(page.getByTestId("plan-error")).toBeVisible();
});
