/**
 * The full AeroLink demonstration (PLAN section 5) against the REAL stack through Caddy, in two browser contexts:
 * an Ops laptop (1440 px) and a pilot phone (375 px). Seven steps, 0 to 6. Run it with `scripts/demo.sh --check`.
 *
 * Environment (set by scripts/demo.sh):
 *   E2E_BASE          https://localhost (or https://localhost:8443, a real domain, ...)
 *   E2E_OPS_PASSWORD  the Judge password. Read from the environment only; never written to a file, a log or a
 *                     screenshot (every screenshot masks password inputs).
 *   E2E_SPEED         the SIM_SPEED the stack runs at (default: set by demo.sh): scales the wait for the landing.
 *   E2E_OUT           screenshot folder (default web/test-results/demo, which is gitignored).
 *
 * The demo O/D, the aircraft and the paths come from backend/eval-results/demo-route.json, read at run time.
 * EPIC-08 ended NO WIN: the AI agrees with shortest path on this network, so the test never asserts a route
 * advantage. It asserts what the demo does show: options with the cost terms and an explanation, a recommended route
 * that is the shortest path ("AI agrees with shortest path") or, if the model ever differs, a distinct shortest option;
 * a flight; and a result card that states facts about a simulated alternative without crediting the AI.
 * Ops appears only to log in, accept its disclaimer, show the QR (and, at the end, rotate the code); the B0-vs-AI numbers
 * are read from backend/eval-results/eval.md, not from an Ops panel.
 */
import { expect, test, type APIResponse, type BrowserContext, type Page } from "@playwright/test";
import { mkdirSync, readFileSync } from "node:fs";
import { resolve } from "node:path";
import { MAP_READY_TIMEOUT } from "../helpers.ts";

const BASE = process.env.E2E_BASE ?? "https://localhost";
const PASSWORD = process.env.E2E_OPS_PASSWORD;
const SPEED = Number(process.env.E2E_SPEED ?? "18");
const OUT = process.env.E2E_OUT ?? resolve(import.meta.dirname, "../../test-results/demo");
const ROUTE_FILE = resolve(import.meta.dirname, "../../../backend/eval-results/demo-route.json");

interface DemoRoute {
  scenario: string;
  origin: string;
  destination: string;
  demo_aircraft_id: string;
  window_s: unknown;
  reason?: string;
  shortest_path: string[];
  ai_path: string[];
  ai_travel_time_s: number;
  shortest_travel_time_s: number;
}

const RANK: Record<string, number> = { low: 0, moderate: 1, heavy: 2 };
const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));

async function json<T>(r: APIResponse, what: string): Promise<T> {
  expect(r.ok(), `${what}: HTTP ${r.status()}`).toBeTruthy();
  return (await r.json()) as T;
}

/**
 * When the page shows a map: wait until it exists and is ready, its tiles are loaded and it has gone idle, so a
 * screenshot never shows a blank map. Pages without a map return at once.
 */
async function mapSettled(page: Page): Promise<void> {
  const map = page.locator('[data-testid="map"]');
  if ((await map.count()) === 0) return;
  await expect(page.locator('[data-testid="map"][data-ready="1"]')).toBeVisible({ timeout: MAP_READY_TIMEOUT });
  await page.waitForFunction(
    () => {
      // eslint-disable-next-line @typescript-eslint/no-explicit-any
      const m = (window as any).__map;
      return !!m && m.loaded() && m.areTilesLoaded() && !m.isMoving();
    },
    undefined,
    { timeout: MAP_READY_TIMEOUT * 2 },
  );
  await page.evaluate(
    () =>
      new Promise<void>((resolve) => {
        // eslint-disable-next-line @typescript-eslint/no-explicit-any
        const m = (window as any).__map;
        m.resize();
        m.once("idle", () => resolve());
        m.triggerRepaint();
      }),
  );
}

/** A screenshot with every password input masked, so no password can reach a file. */
async function shot(page: Page, name: string): Promise<void> {
  await mapSettled(page);
  await page.screenshot({ path: `${OUT}/${name}.png`, mask: [page.locator('input[type="password"]')] });
}

/** The pilot phone scrolls to its cards; this one is taken at the top of the page, where the map is. */
async function shotTop(page: Page, name: string): Promise<void> {
  await page.evaluate(() => window.scrollTo(0, 0));
  await shot(page, name);
}

/** Poll `fn` until it returns a value (not undefined) or the time runs out. */
async function until<T>(what: string, ms: number, everyMs: number, fn: () => Promise<T | undefined>): Promise<T> {
  const end = Date.now() + ms;
  for (;;) {
    const v = await fn();
    if (v !== undefined) return v;
    if (Date.now() > end) throw new Error(`timed out after ${Math.round(ms / 1000)} s waiting for: ${what}`);
    await sleep(everyMs);
  }
}

interface Aircraft {
  id: string;
  lat: number;
  lon: number;
  status: string;
}

test("the PLAN section 5 demonstration, steps 0 to 6", async ({ browser }) => {
  if (!PASSWORD) throw new Error("set E2E_OPS_PASSWORD (scripts/demo.sh does it)");
  const route = JSON.parse(readFileSync(ROUTE_FILE, "utf8")) as DemoRoute;
  const noWin = route.window_s === null;
  const aircraftId = route.demo_aircraft_id;
  mkdirSync(OUT, { recursive: true });

  const ctxOpts = { baseURL: BASE, ignoreHTTPSErrors: true };
  const opsCtx: BrowserContext = await browser.newContext({ ...ctxOpts, viewport: { width: 1440, height: 900 } });
  const pilotCtx: BrowserContext = await browser.newContext({ ...ctxOpts, viewport: { width: 375, height: 740 } });
  const ops = await opsCtx.newPage();
  const pilot = await pilotCtx.newPage();
  const state = async () => (await json<{ aircraft: Aircraft[] }>(await opsCtx.request.get("/api/state"), "/api/state")).aircraft;

  // -------------------------------------------------------------------------------------------------- step 0
  await test.step("0. landing page, Ops login as Judge, Ops disclaimer, QR from /ops, pilot pairs and acknowledges", async () => {
    await ops.goto("/");
    await expect(ops.getByTestId("entry-ops")).toBeVisible();
    await expect(ops.getByTestId("entry-pilot")).toBeVisible();
    await shot(ops, "0-landing");
    await ops.getByTestId("entry-ops").click();
    await expect(ops).toHaveURL(/\/login/);
    await ops.locator('input[name="username"]').fill("Judge");
    await ops.locator('input[name="password"]').fill(PASSWORD);
    await shot(ops, "0-login-masked");
    await ops.getByRole("button", { name: "Log in" }).click();

    await expect(ops.getByTestId("disclaimer-modal")).toBeVisible({ timeout: 20_000 });
    await shot(ops, "0-ops-disclaimer");
    await ops.getByRole("button", { name: "I understand" }).click();
    await expect(ops).toHaveURL(/\/ops$/);
    await expect(ops.getByTestId("whoami")).toContainText("Judge");

    // Start from the beginning of the scenario: every demo aircraft is at its home pad. About 10 s of start-up
    // (POST /api/flights answers 409 sim_unavailable until the scripted run is ready).
    const put = await opsCtx.request.put("/api/scenario", { data: { name: route.scenario } });
    expect(put.status(), "PUT /api/scenario").toBe(200);
    await sleep(10_000);

    await ops.goto("/ops");
    const card = ops.locator(`[data-testid=aircraft-card][data-aircraft-id="${aircraftId}"]`);
    await expect(card).toBeVisible({ timeout: 20_000 });
    const pairingUrl = await card.getAttribute("data-pairing-url");
    expect(pairingUrl, `${aircraftId} has a pairing URL`).toBeTruthy();
    await shot(ops, "0-ops-aircraft-qr");

    // The pilot phone opens the QR link: the code is stripped from the URL, the screen is paired, the pilot
    // disclaimer is shown once.
    const u = new URL(pairingUrl!);
    await pilot.goto(`${u.pathname}${u.search}`);
    await expect(pilot.getByTestId("disclaimer-modal")).toBeVisible({ timeout: 30_000 });
    await shot(pilot, "0-pilot-disclaimer");
    await pilot.getByRole("button", { name: "I understand" }).click();
    await expect(pilot.getByRole("button", { name: "Settings" })).toBeVisible({ timeout: 15_000 });
    await pilot.getByRole("button", { name: "Settings" }).click(); // the callsign lives in the Settings sheet
    await expect(pilot.getByTestId("pilot-callsign")).not.toHaveText("", { timeout: 15_000 });
    await pilot.keyboard.press("Escape");
    expect(new URL(pilot.url()).search, "the pairing code is not left in the URL").not.toContain("code=");
    await expect(pilot.getByTestId("map")).toBeVisible();
    const overflow = await pilot.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
    expect(overflow, "no horizontal scroll at 375 px").toBeLessThanOrEqual(0);
    await shot(pilot, "0-pilot-dashboard");
  });

  // -------------------------------------------------------------------------------------------------- step 1
  let agrees = false;
  await test.step("1. the pilot requests the demo destination: options with a Recommended badge; 'AI agrees with shortest path' when it is the shortest", async () => {
    // The scripted traffic needs a few seconds after the restart before a flight can start; the request itself works at once.
    await expect(pilot.getByTestId("origin")).toBeAttached();
    await pilot.getByRole("button", { name: "Destinations", exact: true }).click();
    // choosing a destination asks for routes straight away
    await pilot.locator(`[data-testid=destinations] [data-site-id="${route.destination}"]`).click();
    await expect(pilot.getByTestId("options")).toBeVisible({ timeout: 30_000 });
    await expect(pilot.getByTestId("plan-error")).toHaveCount(0);
    await expect(pilot.getByTestId("option-recommended"), "exactly one option is Recommended").toHaveCount(1);
    agrees = (await pilot.getByTestId("option-shortest").count()) === 0;
    if (agrees) {
      // The recommended route IS the shortest path: the screen must say so.
      await expect(pilot.getByTestId("agree")).toBeVisible();
      await expect(pilot.getByTestId("agree")).toContainText("AI agrees with shortest path");
    } else {
      // The model chose a different route: the shortest path is a separate, marked option and nothing claims agreement.
      await expect(pilot.getByTestId("option-shortest")).toHaveCount(1);
      await expect(pilot.getByTestId("agree")).toHaveCount(0);
    }
    test.info().annotations.push({ type: "ai-agrees-with-shortest", description: String(agrees) });
    if (noWin) expect(agrees, `demo-route.json says there is no route advantage (${route.reason ?? "window_s null"}), so the AI agrees with shortest path`).toBe(true);
    await pilot.getByTestId("options").scrollIntoViewIfNeeded();
    await shot(pilot, "2-pilot-options");
    await shotTop(pilot, "2-pilot-options-map");
  });

  // -------------------------------------------------------------------------------------------------- step 2
  await test.step("2. the compare panel shows T, P, lambda and C, and the explanation text", async () => {
    await pilot.getByRole("button", { name: "Why this route" }).click();
    const compare = pilot.getByTestId("compare");
    await expect(compare).toBeVisible();
    if (agrees) await expect(pilot.getByTestId("col-both")).toBeVisible();
    else {
      await expect(pilot.getByTestId("col-recommended")).toBeVisible();
      await expect(pilot.getByTestId("col-shortest")).toBeVisible();
    }
    for (const term of ["Travel time T", "Congestion penalty P", "Weight", "Total cost C"]) {
      const cells = await compare.locator("tr", { hasText: term }).locator("td").allTextContents();
      expect(cells.length, `${term} has a value per column`).toBe(agrees ? 1 : 2);
      for (const c of cells) expect(c, `${term} shows a number`).toMatch(/\d/);
    }
    const text = (await pilot.getByTestId("explanation").textContent()) ?? "";
    expect(text.trim().length, "the explanation text is shown").toBeGreaterThan(20);
    await compare.scrollIntoViewIfNeeded();
    await shot(pilot, "3-pilot-compare");
    await pilot.getByRole("button", { name: "Back to the route options" }).click();
  });

  // -------------------------------------------------------------------------------------------------- step 3
  await test.step("3. Go: the demo aircraft flies it through the simulator (moves on the pilot side and in the Ops state)", async () => {
    const start = (await state()).find((a) => a.id === aircraftId);
    expect(start, `${aircraftId} is in the Ops state`).toBeTruthy();
    await pilot.getByRole("button", { name: "Go", exact: true }).click();
    await expect(pilot.getByTestId("flight-panel")).toBeVisible({ timeout: 30_000 });
    await expect(pilot.getByTestId("flight-error")).toHaveCount(0);
    // In the Ops state (`GET /api/state`): the aircraft is flying and its position changes.
    await until(`${aircraftId} flying and away from its pad in the Ops state`, 120_000, 2_000, async () => {
      const a = (await state()).find((x) => x.id === aircraftId);
      return a && a.status === "flying" && (Math.abs(a.lat - start!.lat) > 1e-4 || Math.abs(a.lon - start!.lon) > 1e-4) ? a : undefined;
    });
    // On the pilot side: its own position (the data behind the pilot map) changes too.
    const me0 = await json<{ aircraft: Aircraft | null }>(await pilotCtx.request.get("/api/pilot/me"), "/api/pilot/me");
    await until("the pilot's aircraft position to change", 60_000, 2_000, async () => {
      const me = await json<{ aircraft: Aircraft | null }>(await pilotCtx.request.get("/api/pilot/me"), "/api/pilot/me");
      return me.aircraft && me0.aircraft && (me.aircraft.lat !== me0.aircraft.lat || me.aircraft.lon !== me0.aircraft.lon) ? true : undefined;
    });
    await shot(pilot, "4-pilot-flying");
    await shotTop(pilot, "4-pilot-flying-map");
  });

  // -------------------------------------------------------------------------------------------------- step 4
  await test.step("4. traffic builds on the shortest corridor (predicted, then actual) until the flight lands", async () => {
    const edges = new Set<string>();
    for (let i = 0; i + 1 < route.shortest_path.length; i++) {
      edges.add(`${route.shortest_path[i]}->${route.shortest_path[i + 1]}`);
      edges.add(`${route.shortest_path[i + 1]}->${route.shortest_path[i]}`);
    }
    const timeoutMs = Math.max(2 * (route.ai_travel_time_s / SPEED) * 1000, 120_000) + 180_000;
    let maxNow = 0;
    let maxPredicted = 0;
    await until("the pilot's result card (the flight to land)", timeoutMs, 4_000, async () => {
      const t = await json<{ edges: { edge: string; now: string; in_15_min: string; in_30_min: string }[] }>(await opsCtx.request.get("/api/traffic"), "/api/traffic");
      for (const e of t.edges) {
        if (!edges.has(e.edge)) continue;
        maxNow = Math.max(maxNow, RANK[e.now] ?? 0);
        maxPredicted = Math.max(maxPredicted, RANK[e.in_15_min] ?? 0, RANK[e.in_30_min] ?? 0);
      }
      return (await pilot.getByTestId("result-card").count()) > 0 ? true : undefined;
    });
    expect(Math.max(maxNow, maxPredicted), "traffic above 'low' was seen on a corridor of the shortest path (now or predicted)").toBeGreaterThan(0);
  });

  // -------------------------------------------------------------------------------------------------- step 5
  await test.step("5. the aircraft landed: the result card compares predicted and actual arrival and states the simulated alternative", async () => {
    const card = pilot.getByTestId("result-card");
    await expect(card).toBeVisible();
    await expect(pilot.getByTestId("result-flown")).toContainText("Recommended");
    for (const id of ["result-predicted", "result-actual", "result-time"]) {
      await expect(pilot.getByTestId(id), id).toContainText(/\d/);
    }
    // The role contract: the route flown was recommended AND shortest, so the alternative is the next-best option
    // ("next_best"), or there is none and the card says why. It never credits or blames the AI.
    if ((await pilot.getByTestId("result-alternative").count()) > 0) {
      const alt = (await pilot.getByTestId("result-alternative").textContent()) ?? "";
      const diff = (await pilot.getByTestId("result-difference").textContent()) ?? "";
      expect(alt).toContain("(simulated)");
      expect(diff).toContain("(simulated comparison)");
      if (agrees) expect(alt, "the alternative of a flight on the recommended and shortest route is the next-best route").toContain("next-best");
      expect(alt + diff, "the verdict never credits the AI").not.toMatch(/\bAI\b|AeroLink/);
    } else {
      await expect(pilot.getByTestId("result-no-alternative")).toContainText("No comparison");
    }
    await card.scrollIntoViewIfNeeded();
    await shot(pilot, "6-pilot-result-card");
    await shotTop(pilot, "6-pilot-landed-map");
  });

  // -------------------------------------------------------------------------------------------------- step 6
  await test.step("6. Ops rotates the aircraft's code: the pilot is sent back to the landing page with a message", async () => {
    await ops.goto("/ops");
    const card = ops.locator(`[data-testid=aircraft-card][data-aircraft-id="${aircraftId}"]`);
    await expect(card).toBeVisible();
    await card.getByRole("button", { name: "Rotate code" }).click();
    const dialog = ops.getByRole("dialog", { name: "Rotate code" });
    await expect(dialog).toBeVisible();
    await shot(ops, "8-ops-rotate-confirm");
    await dialog.getByRole("button", { name: "Rotate code" }).click();
    await expect(ops.getByTestId("aircraft-notice")).toContainText("signed out");
    await expect(pilot.getByTestId("landing-notice")).toBeVisible({ timeout: 45_000 });
    expect(new URL(pilot.url()).pathname).toBe("/");
    await shot(pilot, "8-pilot-signed-out");
    await shot(ops, "8-ops-rotated");
  });

  await opsCtx.close();
  await pilotCtx.close();
});
