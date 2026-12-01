import { expect, test } from "@playwright/test";
import { setup } from "./helpers.ts";

test("aircraft cards: QR, pairing url, full screen with Esc, rotate asks to confirm", async ({ page }) => {
  const b = await setup(page, { session: true, ackVersion: "2026-11-30" });
  await page.goto("/ops/aircraft");
  const cards = page.getByTestId("aircraft-card");
  await expect(cards).toHaveCount(4);

  // each card renders its QR (the backend SVG) and exposes the URL inside it
  for (const card of await page.locator("[data-aircraft-id^=demo-]").all()) {
    const img = card.locator("img.qr");
    await expect(img).toBeVisible();
    await expect.poll(() => img.evaluate((i: HTMLImageElement) => i.naturalWidth)).toBeGreaterThan(0);
  }
  const first = cards.first();
  await expect(first).toHaveAttribute("data-pairing-url", /\/device\/demo-01\?code=/);
  await expect(first).toContainText("DEMO1");
  await expect(first).toContainText("Demo");
  await expect(cards.nth(3)).toContainText("Unit");
  await expect(first.getByTestId("aircraft-status")).toHaveText("flying");
  // a unit's code exists only as a hash: no pairing url, no QR image, a plain note instead
  const unit = cards.nth(3);
  await expect(unit).not.toHaveAttribute("data-pairing-url", /.*/);
  await expect(unit.getByTestId("qr-once")).toHaveText("QR shown once at provisioning");
  await expect(unit.locator("img.qr")).toHaveCount(0);

  // full screen opens and closes with Esc
  await first.getByRole("button", { name: "Show full screen" }).click();
  const full = page.getByRole("dialog", { name: "QR code for DEMO1" });
  await expect(full).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(full).toHaveCount(0);

  // rotate: confirm first; cancel does nothing, confirm calls POST .../rotate-code
  await first.getByRole("button", { name: "Rotate code" }).click();
  await expect(page.getByRole("dialog", { name: "Rotate code" })).toContainText("signs out every pilot screen");
  await page.getByRole("button", { name: "Cancel" }).click();
  expect(b.rotateCalls).toEqual([]);
  await first.getByRole("button", { name: "Rotate code" }).click();
  await page.getByRole("dialog", { name: "Rotate code" }).getByRole("button", { name: "Rotate code" }).click();
  await expect(page.getByTestId("aircraft-notice")).toContainText("New code for DEMO1");
  expect(b.rotateCalls).toEqual(["demo-01"]);
});

test("aircraft status updates live from the snapshot", async ({ page }) => {
  const b = await setup(page, { session: true, ackVersion: "2026-11-30" });
  await page.goto("/ops/aircraft");
  const demo2 = page.locator('[data-aircraft-id="demo-02"]');
  await expect(demo2.getByTestId("aircraft-status")).toHaveText("idle");
  const s: any = structuredClone(b.last);
  s.aircraft.find((a: any) => a.id === "demo-02").status = "paired";
  await expect.poll(async () => {
    b.push(s);
    return demo2.getByTestId("aircraft-status").textContent();
  }).toBe("paired");
});

test("/ops/aircraft without a session goes to login", async ({ page }) => {
  await setup(page);
  await page.goto("/ops/aircraft");
  await expect(page).toHaveURL(/\/login\?next=%2Fops%2Faircraft$/);
});
