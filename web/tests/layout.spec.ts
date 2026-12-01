import { expect, test, type Page } from "@playwright/test";
import { MAP_READY_TIMEOUT, setup, SHOTS } from "./helpers.ts";

const BANNER = "Prototype · advisory only · not certified · not for flight · not ATC";

async function check(page: Page, path: string, shot: string, project: string) {
  await page.goto(path);
  if (path === "/login") await expect(page.getByLabel("Username")).toBeVisible();
  if (path.startsWith("/ops")) {
    await expect(page.getByTestId("whoami")).toBeVisible();
    if (path === "/ops") await expect(page.getByTestId("map")).toHaveAttribute("data-ready", "1", { timeout: MAP_READY_TIMEOUT });
    if (path === "/ops/aircraft") await expect(page.getByTestId("aircraft-card").first().locator("img.qr")).toBeVisible();
    await expect(page.getByTestId("connection")).toHaveAttribute("data-state", "live");
  }
  const line = page.getByTestId("disclaimer-line");
  await expect(line).toHaveText(BANNER);
  await expect(line).toBeInViewport();
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
  expect(overflow, "no horizontal page scroll").toBeLessThanOrEqual(0);
  await page.screenshot({ path: `${SHOTS}/${shot}-${project}.png` });
}

for (const [path, name] of [["/", "landing"], ["/login", "login"], ["/ops", "ops"], ["/ops/aircraft", "aircraft"]] as const) {
  test(`disclaimer line visible on ${path}`, async ({ page }, info) => {
    await setup(page, { session: path !== "/login", ackVersion: "2026-11-30", basemap: true });
    await check(page, path, name, info.project.name);
  });
}

test("the disclaimer line falls back to the built-in text when the API is down", async ({ page }) => {
  await setup(page);
  await page.route(/\/api\/disclaimer$/, (r) => r.fulfill({ status: 503, body: "down" }));
  await page.goto("/");
  await expect(page.getByTestId("disclaimer-line")).toHaveText(BANNER);
});

test("screenshots: login error and the Ops disclaimer modal", async ({ page }, info) => {
  const b = await setup(page, { basemap: true });
  await page.goto("/login");
  await page.getByLabel("Username").fill("Judge");
  await page.getByLabel("Password").fill("wrong");
  await page.getByRole("button", { name: "Log in" }).click();
  await expect(page.getByTestId("login-error")).toBeVisible();
  await page.screenshot({ path: `${SHOTS}/login-error-${info.project.name}.png` });
  b.session = true;
  await page.getByLabel("Password").fill("anything-goes");
  await page.getByRole("button", { name: "Log in" }).click();
  await expect(page.getByTestId("disclaimer-modal")).toBeVisible();
  await page.screenshot({ path: `${SHOTS}/ops-disclaimer-modal-${info.project.name}.png` });
});
