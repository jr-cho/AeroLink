import { expect, test } from "@playwright/test";
import { setup } from "./helpers.ts";

test("landing shows both entry buttons; Ops goes to /login and Pilot to /pilot/pair", async ({ page }) => {
  await setup(page);
  await page.goto("/");
  await expect(page.getByRole("heading", { name: "AeroLink", level: 1 })).toBeVisible();
  await expect(page.getByText("AI predicts air traffic and arrival times to recommend routes. Advisory only.")).toBeVisible();
  await expect(page.getByTestId("entry-pilot")).toContainText("Pilot: scan QR code");
  await expect(page.getByTestId("entry-ops")).toBeVisible();

  await page.getByTestId("entry-ops").click();
  await expect(page).toHaveURL(/\/login$/);
  await page.goBack();
  await page.getByTestId("entry-pilot").click();
  await expect(page).toHaveURL(/\/pilot\/pair$/);
});

test("/pilot without a pilot session goes back to the landing page", async ({ page }) => {
  await setup(page);
  await page.goto("/pilot");
  await expect(page).toHaveURL(/\/$/);
});
