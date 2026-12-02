import { expect, test, type Page } from "@playwright/test";
import { resolve } from "node:path";
import { NETWORK } from "./mock/backend.ts";
import { mapReady, mapSettled, openPilot, requestOrlando } from "./pilot-helpers.ts";
import { makeOffer, OFFER_ID, PATH_AI, PATH_SHORTEST, type PilotMock } from "./pilot-mock.ts";

// The in-flight "faster route" popup against the mocked backend. Screenshots go to .work/reroute/screens (not a baseline).
const SHOTS = resolve(import.meta.dirname, "../../.work/reroute/screens");
const SECONDS = /\d+\s*s\b/;

/** Plan Orlando, press Go, and wait for guidance. */
async function fly(page: Page): Promise<PilotMock> {
  const m = await openPilot(page);
  await requestOrlando(page);
  await page.getByRole("button", { name: "Go", exact: true }).click();
  await expect(page.getByTestId("flight-panel")).toBeVisible();
  return m;
}

const popup = (page: Page) => page.getByTestId("reroute-offer");

function offerNow(m: PilotMock, over = {}) {
  m.offer = makeOffer(m.flight!.flight_id, over);
  m.push();
}

const pt = (id: string) => NETWORK.features.find((f: any) => f.geometry.type === "Point" && f.properties.id === id)!.geometry.coordinates as [number, number];

/** Does the flight's route line on the map pass through node `id`? */
function routePassesThrough(page: Page, id: string): Promise<boolean> {
  const [lon, lat] = pt(id);
  return page.evaluate(
    async ([lo, la]) => {
      const data = await (window as any).__map.getSource("routes").getData();
      return data.features.some((f: any) => f.properties.role === "base" && f.geometry.coordinates.some((c: number[]) => Math.abs(c[0]! - lo!) < 1e-6 && Math.abs(c[1]! - la!) < 1e-6));
    },
    [lon, lat],
  );
}

const offerLineDrawn = (page: Page) => page.evaluate(() => !!(window as any).__map.getSource("reroute-offer"));

test("the popup appears while flying with an offer, in minutes only, with the offered route dashed on the map", async ({ page }) => {
  const m = await fly(page);
  await expect(popup(page)).toHaveCount(0);
  offerNow(m);
  await expect(popup(page)).toBeVisible();
  await expect(popup(page)).toHaveAttribute("role", "alertdialog");
  await expect(page.getByRole("heading", { name: "Faster route available" })).toBeVisible();
  await expect(page.getByTestId("reroute-explanation")).toHaveText("A faster route via Bartow is available: about 8 min sooner.");
  await expect(page.getByTestId("reroute-reason")).toContainText("aircraft are flying at 40% of normal speed");
  await expect(page.getByTestId("reroute-saving")).toHaveCount(0); // the explanation already says it
  await expect(popup(page)).toContainText("Advisory only. You decide.");
  expect(await popup(page).innerText()).not.toMatch(SECONDS);
  for (const name of ["Switch", "Keep my route"]) expect((await page.getByRole("button", { name, exact: true }).boundingBox())!.height).toBeGreaterThanOrEqual(48);
  await mapReady(page);
  await expect.poll(() => offerLineDrawn(page)).toBe(true);
  // the dashed line starts at the switch node, not at the origin
  const dashed = await page.evaluate(async () => (await (window as any).__map.getSource("reroute-offer").getData()).geometry.coordinates as number[][]);
  const near = (c: number[], id: string) => Math.abs(c[0]! - pt(id)[0]) < 1e-6 && Math.abs(c[1]! - pt(id)[1]) < 1e-6;
  expect(near(dashed[0]!, "wp-lakeland")).toBe(true);
  expect(near(dashed.at(-1)!, "ev-orl")).toBe(true);
  expect(dashed.some((c) => near(c, "ev-lal"))).toBe(false);
});

test("no popup without a flight, once landed, or for another flight", async ({ page }) => {
  const m = await openPilot(page);
  // browsing: no flight
  m.offer = makeOffer("00000000-0000-4000-8000-000000000001");
  m.push();
  await page.waitForTimeout(500);
  await expect(popup(page)).toHaveCount(0);
  await requestOrlando(page);
  await page.getByRole("button", { name: "Go", exact: true }).click();
  await expect(page.getByTestId("flight-panel")).toBeVisible();
  // an offer for another flight
  m.push();
  await page.waitForTimeout(500);
  await expect(popup(page)).toHaveCount(0);
  // landed
  offerNow(m);
  await expect(popup(page)).toBeVisible();
  m.offer = makeOffer(m.flight!.flight_id);
  m.land(true);
  await expect(page.getByTestId("result-card")).toBeVisible();
  await expect(popup(page)).toHaveCount(0);
});

test("Switch posts the accept decision, then the flight follows the new route", async ({ page }) => {
  const m = await fly(page);
  m.rerouteDelay = 700;
  await mapReady(page);
  await expect.poll(() => routePassesThrough(page, "wp-haines-city")).toBe(true); // on PATH_AI
  expect(PATH_AI).toContain("wp-haines-city");
  expect(PATH_SHORTEST).not.toContain("wp-haines-city");
  offerNow(m);
  await expect(popup(page)).toBeVisible();
  await page.getByRole("button", { name: "Switch", exact: true }).click();
  await expect(page.getByTestId("reroute-spinner")).toBeVisible();
  await expect(page.getByRole("button", { name: "Switch", exact: true })).toBeDisabled();
  await expect(page.getByRole("button", { name: "Keep my route" })).toBeDisabled();
  await expect(popup(page)).toHaveCount(0);
  expect(m.reroutePosts).toHaveLength(1);
  const post = m.reroutePosts[0]!;
  expect(post.flight_id).toBe(m.flight!.flight_id);
  expect(Object.keys(post.body).sort()).toEqual(["decision", "message_id", "offer_id", "schema_version"]);
  expect(post.body).toMatchObject({ schema_version: "5.0", offer_id: OFFER_ID, decision: "accept" });
  expect(post.body.message_id).toMatch(/^[0-9a-f-]{36}$/);
  expect(m.flight!.option.path).toEqual(PATH_SHORTEST);
  await expect.poll(() => routePassesThrough(page, "wp-haines-city")).toBe(false);
  await expect.poll(() => offerLineDrawn(page)).toBe(false);
  m.push(); // later snapshots carry no offer and the new path
  await page.waitForTimeout(400);
  await expect(popup(page)).toHaveCount(0);
});

test("a switched flight's result card compares with the original route in minutes", async ({ page }) => {
  const m = await fly(page);
  offerNow(m);
  await page.getByRole("button", { name: "Switch", exact: true }).click();
  await expect(popup(page)).toHaveCount(0);
  m.land(true, "after-reroute");
  await expect(page.getByTestId("result-card")).toBeVisible();
  await expect(page.getByTestId("result-flown")).toHaveText("Rerouted in flight");
  await expect(page.getByTestId("result-alternative")).toHaveText("On your original route this flight would have taken 27 min (simulated).");
  await expect(page.getByTestId("result-difference")).toHaveText("Switching saved about 2 min (simulated comparison).");
});

test("Keep my route closes the popup at once, posts decline and the popup never returns for that offer", async ({ page }) => {
  const m = await fly(page);
  offerNow(m);
  await page.getByRole("button", { name: "Keep my route" }).click();
  await expect(popup(page)).toHaveCount(0);
  await expect.poll(() => m.reroutePosts.length).toBe(1);
  expect(m.reroutePosts[0]!.body).toMatchObject({ schema_version: "5.0", offer_id: OFFER_ID, decision: "decline" });
  expect(m.flight!.option.path).toEqual(PATH_AI);
  await expect.poll(() => offerLineDrawn(page)).toBe(false);
  m.push(); // the backend still carries the same offer
  await page.waitForTimeout(500);
  await expect(popup(page)).toHaveCount(0);
  // a different offer does show
  offerNow(m, { offer_id: "8e4a7d2f-3c5b-4d9f-a021-4b6c7d8e9fa1" });
  await expect(popup(page)).toBeVisible();
});

test("the popup goes away when the offer disappears and is replaced by a new offer id", async ({ page }) => {
  const m = await fly(page);
  offerNow(m);
  await expect(popup(page)).toBeVisible();
  m.offer = null;
  m.push();
  await expect(popup(page)).toHaveCount(0);
  offerNow(m);
  await expect(popup(page)).toBeVisible();
  offerNow(m, { offer_id: "8e4a7d2f-3c5b-4d9f-a021-4b6c7d8e9fa1", explanation: "A faster route via Plant City is available: about 3 min sooner.", saving_s: 180 });
  await expect(page.getByTestId("reroute-explanation")).toContainText("about 3 min sooner");
  await expect(popup(page)).toHaveCount(1);
});

test("409 offer_expired closes the popup and shows a short notice that hides itself", async ({ page }) => {
  const m = await fly(page);
  m.rerouteFail = { status: 409, body: { detail: { error: "offer_expired", message: "that offer is no longer open" } } };
  offerNow(m);
  await page.getByRole("button", { name: "Switch", exact: true }).click();
  await expect(popup(page)).toHaveCount(0);
  await expect(page.getByTestId("reroute-notice")).toHaveText("That route is no longer available.");
  await expect(page.getByTestId("reroute-notice")).toHaveCount(0, { timeout: 8000 });
});

test("another error stays in the popup and the buttons work again", async ({ page }) => {
  const m = await fly(page);
  m.rerouteFail = { status: 503, body: { detail: { error: "demo_flight_unavailable", message: "the simulator cannot take this change" } } };
  offerNow(m);
  await page.getByRole("button", { name: "Switch", exact: true }).click();
  await expect(page.getByTestId("reroute-error")).toContainText("AeroLink had a problem");
  await expect(popup(page)).toBeVisible();
  await expect(page.getByRole("button", { name: "Switch", exact: true })).toBeEnabled();
  await expect(page.getByRole("button", { name: "Keep my route" })).toBeEnabled();
});

test("a lost session on Switch leaves the screen", async ({ page }) => {
  const m = await fly(page);
  m.rerouteFail = { status: 401, body: { detail: { error: "session_required", message: "pair this screen first" } } };
  offerNow(m);
  await page.getByRole("button", { name: "Switch", exact: true }).click();
  await expect(page).toHaveURL(/expired/);
});

// Screenshots for review (day and night, phone and tablet, plus the small landscape size).
for (const size of [
  { name: "375x812", width: 375, height: 812 },
  { name: "932x430", width: 932, height: 430 },
  { name: "1180x820", width: 1180, height: 820 },
]) {
  for (const night of [false, true]) {
    test(`popup screenshot ${size.name} ${night ? "night" : "day"}`, async ({ page }) => {
      test.setTimeout(90_000);
      await page.setViewportSize({ width: size.width, height: size.height });
      await page.addInitScript((n) => { try { localStorage.setItem("aerolink.pilot.night", n); } catch { /* no storage */ } }, night ? "1" : "0"); // Day / Night chosen: screenshots must not depend on the clock
      const m = await openPilot(page, { basemap: true });
      await requestOrlando(page);
      await page.getByRole("button", { name: "Go", exact: true }).click();
      await expect(page.getByTestId("flight-panel")).toBeVisible();
      offerNow(m);
      await expect(popup(page)).toBeVisible();
      await mapSettled(page, true);
      await page.waitForTimeout(450);
      // the popup must leave the maneuver card, the trip bar and the round buttons uncovered
      const box = (await popup(page).boundingBox())!;
      for (const sel of ["[data-testid=maneuver]", "[data-testid=flight-panel]", "[data-testid=settings-btn]", "[data-testid=ai-btn]"]) {
        const o = await page.locator(sel).boundingBox();
        if (!o) continue;
        const overlap = box.x < o.x + o.width && box.x + box.width > o.x && box.y < o.y + o.height && box.y + box.height > o.y;
        expect(overlap, `popup overlaps ${sel}`).toBe(false);
      }
      expect(box.y + box.height).toBeLessThanOrEqual(size.height);
      // nothing in the popup is clipped or needs scrolling
      const clip = await page.evaluate(() => {
        const sc = document.querySelector(".ro-scroll") as HTMLElement;
        const r = document.querySelector("[data-testid=reroute-reason]") as HTMLElement;
        const bottom = sc.getBoundingClientRect().bottom;
        return { scroll: sc.scrollHeight - sc.clientHeight, reasonBelow: r.getBoundingClientRect().bottom - bottom };
      });
      expect(clip.scroll).toBeLessThanOrEqual(0);
      expect(clip.reasonBelow).toBeLessThanOrEqual(0);
      await page.screenshot({ path: `${SHOTS}/reroute-popup-${size.name}-${night ? "night" : "day"}.png` });
    });
  }
}
