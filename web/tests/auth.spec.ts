import { expect, test } from "@playwright/test";
import { setup, throwaway } from "./helpers.ts";
import { LIMITED_PASSWORD, WRONG_PASSWORD } from "./mock/backend.ts";

test("/ops without a session goes to /login?next=/ops", async ({ page }) => {
  await setup(page);
  await page.goto("/ops");
  await expect(page).toHaveURL(/\/login\?next=%2Fops$/);
  await expect(page.getByLabel("Username")).toHaveValue("");
  await expect(page.getByLabel("Password")).toHaveValue("");
});

test("a wrong login shows the error; 429 shows the wait message", async ({ page }) => {
  const b = await setup(page);
  await page.goto("/login");
  await page.getByLabel("Username").fill("Judge");
  await page.getByLabel("Password").fill(WRONG_PASSWORD);
  await page.getByLabel("Password").press("Enter"); // Enter submits
  await expect(page.getByTestId("login-error")).toHaveText("Wrong username or password");
  await page.getByLabel("Password").fill(LIMITED_PASSWORD);
  await page.getByRole("button", { name: "Log in" }).click();
  await expect(page.getByTestId("login-error")).toHaveText("Too many attempts, wait a minute");
  expect(b.loginPosts).toBe(2);
});

test("good login: disclaimer modal, I understand, /ops with the name; it stays away; new version brings it back; logout", async ({ page }) => {
  const b = await setup(page);
  await page.goto("/ops");
  await expect(page).toHaveURL(/\/login\?next=%2Fops$/);
  await page.getByLabel("Username").fill("Judge");
  await page.getByLabel("Password").fill(throwaway());
  await page.getByLabel("Password").press("Enter");

  // the Ops disclaimer modal, with the Ops text from /api/disclaimer
  await expect(page).toHaveURL(/\/ops$/);
  const modal = page.getByTestId("disclaimer-modal");
  await expect(modal).toBeVisible();
  await expect(page.getByTestId("disclaimer-text")).toHaveText(b.disclaimer.ops);
  // the dashboard is not usable behind it
  await expect(page.locator(".ops-gate")).toHaveAttribute("inert", "");
  await page.getByRole("button", { name: "I understand" }).click();
  await expect(modal).toHaveCount(0);
  expect(b.ackPosts).toEqual([{ version: b.disclaimer.version }]);
  await expect(page.getByTestId("whoami")).toHaveText("Judge");

  // it does not come back in the same session (navigate within the app and reload)
  await page.getByRole("link", { name: "Aircraft" }).click();
  await expect(page).toHaveURL(/\/ops\/aircraft$/);
  await expect(modal).toHaveCount(0);
  await page.reload();
  await expect(page.getByTestId("whoami")).toHaveText("Judge");
  await expect(modal).toHaveCount(0);

  // a new disclaimer version brings it back
  b.disclaimer = { ...b.disclaimer, version: "2027-01-01" };
  await page.reload();
  await expect(modal).toBeVisible();
  await page.getByRole("button", { name: "I understand" }).click();
  await expect(modal).toHaveCount(0);
  expect(b.ackPosts.at(-1)).toEqual({ version: "2027-01-01" });

  // logout -> /login
  await page.getByRole("button", { name: "Log out" }).click();
  await expect(page).toHaveURL(/\/login$/);
  await page.goto("/ops");
  await expect(page).toHaveURL(/\/login\?next=%2Fops$/);
});
