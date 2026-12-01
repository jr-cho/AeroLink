import { resolve } from "node:path";
import { expect, test, type Page } from "@playwright/test";
import { MAP_READY_TIMEOUT, SHOTS, setup } from "./helpers.ts";
import { EVAL, FLIGHT_RESULT, sourceData, snapshot, trafficEdges, type MockBackend } from "./mock/backend.ts";
import { READYZ_DEGRADED, READYZ_OK, type EvalBody } from "./mock/shapes.ts";

let b: MockBackend;

const ready = (page: Page) => expect(page.getByTestId("map")).toHaveAttribute("data-ready", "1", { timeout: MAP_READY_TIMEOUT });

async function aircraftOnMap(page: Page): Promise<Record<string, [number, number]>> {
  const d = await sourceData(page, "aircraft");
  return Object.fromEntries((d?.features ?? []).map((f: any) => [f.properties.id, f.geometry.coordinates]));
}
async function corridorLevel(page: Page, edge: string): Promise<string | undefined> {
  const [from, to] = edge.split("->");
  const d = await sourceData(page, "corridors");
  return d?.features.find((f: any) => f.properties.from === from && f.properties.to === to)?.properties.level;
}

test.beforeEach(async ({ page }) => {
  b = await setup(page, { session: true, ackVersion: "2026-11-30" });
});

test("shows N aircraft from the snapshot; a second snapshot moves them", async ({ page }) => {
  await page.goto("/ops");
  await ready(page);
  await expect(page.getByTestId("aircraft-count")).toContainText("3 aircraft");
  await expect.poll(async () => Object.keys(await aircraftOnMap(page)).sort()).toEqual(["demo-01", "demo-02", "sim-p03"]);
  const before = (await aircraftOnMap(page))["demo-01"]!;

  // push a second snapshot with one aircraft fewer, and the flying ones moved
  const second: any = snapshot(4);
  second.aircraft = second.aircraft.filter((a: any) => a.id !== "demo-02");
  await expect(page.getByTestId("connection")).toHaveAttribute("data-state", "live");
  b.push(second);
  await expect(page.getByTestId("aircraft-count")).toContainText("2 aircraft");
  await expect.poll(async () => (await aircraftOnMap(page))["demo-01"]![0]).toBeGreaterThan(before[0]);
});

test("the horizon toggle changes corridor colours to the predicted levels", async ({ page }) => {
  await page.goto("/ops");
  await ready(page);
  const e = trafficEdges()[1]!; // low now, heavy in 15 and 30 minutes
  await expect.poll(() => corridorLevel(page, e.edge)).toBe("low");
  await page.getByRole("button", { name: "+15 min" }).click();
  await expect.poll(() => corridorLevel(page, e.edge)).toBe("heavy");
  await expect(page.getByTestId("aircraft-count")).toContainText("predicted +15 min");
  await page.getByRole("button", { name: "Now" }).click();
  await expect.poll(() => corridorLevel(page, e.edge)).toBe("low");
  // the hotspots panel lists the heavy corridors of the horizon
  await page.getByRole("button", { name: "+30 min" }).click();
  await expect(page.getByTestId("hotspots-in_30_min").locator("li").first()).toContainText(" to ");
});

test("the scenario switch sends PUT /api/scenario with the chosen name", async ({ page }) => {
  await page.goto("/ops/demo");
  await expect(page.getByTestId("scenario-current")).toHaveText("demo_congestion");
  await page.getByRole("combobox", { name: "Scenario" }).selectOption("nominal_day");
  await page.getByRole("button", { name: "Switch" }).click();
  await expect.poll(() => b.scenarioPuts).toEqual([{ name: "nominal_day" }]);
  await page.getByRole("button", { name: "Restart" }).click();
  await expect.poll(() => b.scenarioPuts.length).toBe(2);
});

test("heartbeat-only stretches keep the connection live and leave the data alone", async ({ page }) => {
  await page.goto("/ops");
  await expect(page.getByTestId("aircraft-count")).toContainText("3 aircraft");
  for (let i = 0; i < 4; i++) {
    b.heartbeat();
    await page.waitForTimeout(250);
  }
  await expect(page.getByTestId("connection")).toHaveAttribute("data-state", "live");
  await expect(page.getByTestId("aircraft-count")).toContainText("3 aircraft");
});

test("a dropped WebSocket shows reconnecting and recovers", async ({ page }) => {
  await page.goto("/ops");
  const conn = page.getByTestId("connection");
  await expect(conn).toHaveAttribute("data-state", "live");
  expect(b.sockets.length).toBeGreaterThan(0);
  b.refuse = true;
  b.drop();
  await expect(conn).toHaveAttribute("data-state", "reconnecting");
  await expect(page.getByText(/Data may be out of date/)).toBeVisible();
  b.refuse = false;
  await expect(conn).toHaveAttribute("data-state", "live", { timeout: 10_000 });
});

test("readyz forecaster cv + degraded shows the fallback badge; the AI model otherwise", async ({ page }) => {
  await page.goto("/ops");
  await expect(page.getByTestId("forecaster-badge")).toHaveText("AI model");
  b.readyz = READYZ_DEGRADED;
  await page.reload();
  await expect(page.getByTestId("forecaster-badge")).toHaveText("Fallback model (cv)");
});

test("Demo tab: prediction vs actual and flight results", async ({ page }) => {
  await page.goto("/ops/demo");
  await expect(page.getByTestId("accuracy-live")).toContainText("41 s");
  await expect(page.getByTestId("eval-table")).toContainText("Door-to-door, mean");
  await expect(page.getByTestId("eval-table")).toContainText("0 of");
  await expect(page.getByTestId("eval-scenarios").locator("tbody tr")).toHaveCount(EVAL.scenarios.length);
  const s: any = snapshot(0);
  s.flight_results = [FLIGHT_RESULT];
  b.push(s);
  const res = page.getByTestId("flight-result");
  await expect(res).toContainText("DEMO1");
  await expect(res).toContainText("simulated alternative (shortest): 1290 s");
});

test("the aircraft popover opens from a click on the map", async ({ page }) => {
  await page.goto("/ops");
  await ready(page);
  // click an aircraft on the map: pixel from the map projection, once the map has settled
  await page.evaluate(() => new Promise<void>((r) => { const m = (window as any).__map; m.resize(); m.once('idle', () => r()); m.triggerRepaint(); }));
  const pt = await page.evaluate(() => {
    const m = (window as any).__map;
    const p = m.project([-81.721, 28.1021]);
    const r = m.getContainer().getBoundingClientRect();
    return { x: r.left + p.x, y: r.top + p.y };
  });
  await page.mouse.click(pt.x, pt.y);
  const pop = page.getByTestId("aircraft-popover");
  await expect(pop).toContainText("DEMO1");
  await expect(pop).toContainText("demo-01");
  await expect(pop).toContainText("113 kt");
});

test("the map draws overlays with no basemap", async ({ page }) => {
  await page.goto("/ops");
  await ready(page);
  const info = await page.evaluate(() => {
    const m = (window as any).__map;
    return { layers: m.getStyle().layers.map((l: any) => l.id), sources: Object.keys(m.getStyle().sources) };
  });
  expect(info.sources).not.toContain("protomaps");
  expect(info.layers).toContain("background");
  expect(info.layers).toEqual(expect.arrayContaining(["corridor-line", "site-dot", "aircraft-symbol"]));
  const sites = await sourceData(page, "sites");
  expect(sites.features).toHaveLength(6); // only the eVTOL destination sites, not the helipads
  const corridors = await sourceData(page, "corridors");
  expect(corridors.features.length).toBeGreaterThan(10);
});

test("Operations side panel: Needs attention first, then Congestion hotspots; the demo panels are not here", async ({ page }) => {
  await page.goto("/ops");
  await ready(page);
  const h2 = page.getByRole("complementary", { name: "Monitoring panels" }).locator("h2");
  await expect(h2).toHaveText([/^Needs attention \(\d+\)$/, "Congestion hotspots"]);
  for (const id of ["accuracy-panel", "eval-panel", "flight-results", "scenario-panel"]) await expect(page.getByTestId(id)).toHaveCount(0);
});

test("Demo tab: the panels in order, and no map", async ({ page }) => {
  await page.goto("/ops/demo");
  await expect(page.getByTestId("eval-panel")).toBeVisible();
  const h2 = page.getByTestId("demo-page").locator("h2");
  await expect(h2).toHaveText(["AI prediction vs actual", "Results: shortest path vs AI", "Simulation scenario"]);
  await expect(page.getByTestId("map")).toHaveCount(0);
});

test("eval panel: the real eval.json (demo window null) shows the NO-WIN line, SYNTHETIC and the per-scenario table", async ({ page }) => {
  expect(EVAL.demo.window_s).toBeNull();
  await page.goto("/ops/demo");
  const panel = page.getByTestId("eval-panel");
  const nowin = panel.getByTestId("eval-demo-nowin");
  await expect(nowin).toBeVisible();
  await expect(nowin).toContainText("No AI route advantage");
  await expect(nowin).toContainText(EVAL.demo.reason!);
  await expect(panel.getByTestId("eval-demo-window")).toHaveCount(0);
  await expect(panel.getByTestId("eval-meta")).toContainText("SYNTHETIC");
  await expect(panel.getByTestId("eval-meta")).toContainText("AI better in 0, equal in 9, worse in 0");
  // headline: B0 vs AI, door-to-door, ETA error/coverage, recommendation frequency (0 of 269 requests differ)
  const requests = EVAL.scenarios.reduce((a, s) => a + (s.configs.AI.recommendation_frequency?.requests ?? 0), 0);
  await expect(panel.getByTestId("eval-table")).toContainText(`0 of ${requests} (0%)`);
  await expect(panel.getByTestId("eval-table")).toContainText("ETA inside p10-p90");
  // per scenario: the demo row carries the SYNTHETIC label, others do not
  const demoRow = panel.getByTestId("eval-row-demo_congestion");
  await expect(demoRow).toContainText("SYNTHETIC");
  await expect(demoRow).toContainText("2490 s");
  await expect(demoRow).toContainText("+0.0 s");
  await expect(demoRow).toContainText("0/10");
  await expect(panel.getByTestId("eval-row-nominal_day")).not.toContainText("SYNTHETIC");
  await expect(panel.getByTestId("eval-scenarios").locator("tbody tr")).toHaveCount(9);
  await panel.screenshot({ path: `${SHOTS}/ops-eval-panel.png` });
});

test("eval panel: a non-null demo window is shown, with no NO-WIN line", async ({ page }) => {
  const body: EvalBody = structuredClone(EVAL);
  body.demo.window_s = 480;
  body.demo.reason = undefined;
  b.evalBody = body;
  await page.goto("/ops/demo");
  await expect(page.getByTestId("eval-demo-window")).toContainText("8 min");
  await expect(page.getByTestId("eval-demo-nowin")).toHaveCount(0);
});

test("eval panel: when /api/eval fails the panel says so and the live part still works", async ({ page }) => {
  b.evalFails = true;
  await page.goto("/ops/demo");
  await expect(page.getByTestId("eval-panel")).toContainText("No evaluation results available.");
  await expect(page.getByTestId("accuracy-live")).toContainText("41 s");
  await expect(page.getByTestId("eval-table")).toHaveCount(0);
});

test("eval panel: a body of the old (pre-eval.json) shape is rejected, not rendered", async ({ page }) => {
  b.evalBody = { generated_for: "old", summary: { trips: 1 }, scenarios: [] } as unknown as EvalBody;
  await page.goto("/ops/demo");
  await expect(page.getByTestId("eval-panel")).toContainText("No evaluation results available.");
});

// ---------------------------------------------------------------------------------------------------------------
// Operations: needs attention, congestion hotspots and the flights board (crafted snapshots)

const attention = (page: Page) => page.getByTestId("attention-panel");
const clock = (page: Page, iso: string) => page.evaluate((t) => new Date(t).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" }), iso);

/** The baseline snapshot, changed by `edit` (a copy: the mock's own object stays as it is). */
function crafted(edit: (s: any) => void, step = 0): any {
  const s: any = snapshot(step);
  edit(s);
  return s;
}
const shiftSec = (iso: string, sec: number) => new Date(new Date(iso).getTime() + sec * 1000).toISOString();

test("Needs attention: quiet baseline, and the Operations/Aircraft/Demo tabs", async ({ page }) => {
  await page.goto("/ops");
  await expect(attention(page)).toContainText("Needs attention (0)");
  await expect(attention(page).getByText("Nothing needs attention")).toBeVisible();
  const tabs = page.getByRole("navigation", { name: "Views" });
  await expect(tabs.getByRole("link")).toHaveText(["Operations", "Aircraft", "Demo"]);
  await expect(tabs.getByRole("link", { name: "Operations" })).toHaveAttribute("aria-current", "page");
  await tabs.getByRole("link", { name: "Demo" }).click();
  await expect(page).toHaveURL(/\/ops\/demo$/);
  await expect(page.getByTestId("demo-page")).toBeVisible();
  await tabs.getByRole("link", { name: "Aircraft" }).click();
  await expect(page).toHaveURL(/\/ops\/aircraft$/);
});

test("Needs attention: running late fires when live ETA passes the likely range, selects the aircraft on click, and clears", async ({ page }) => {
  await page.goto("/ops");
  await ready(page);
  await expect(attention(page)).toContainText("Needs attention (0)");
  b.push(crafted((s) => { s.flights[0].live_eta = shiftSec(s.flights[0].predicted_eta, 7 * 60); }));
  const item = attention(page).getByTestId("attention-item");
  await expect(item).toHaveText("DEMO1 running late: +7 min");
  await expect(attention(page)).toContainText("Needs attention (1)");
  await item.getByRole("button").click();
  await expect(page.getByTestId("aircraft-popover")).toContainText("DEMO1");
  b.push(snapshot(0));
  await expect(attention(page).getByText("Nothing needs attention")).toBeVisible();
});

test("Needs attention: no signal fires above 30 s and clears when the aircraft is seen again", async ({ page }) => {
  await page.goto("/ops");
  await expect(attention(page)).toContainText("Needs attention (0)");
  b.push(crafted((s) => { s.aircraft[2].last_seen = shiftSec(s.server_time, -45); }));
  await expect(attention(page).getByTestId("attention-item")).toHaveText("SIMP03 no signal for 45 s");
  b.push(crafted((s) => { s.aircraft[2].last_seen = shiftSec(s.server_time, -30); }));
  await expect(attention(page).getByText("Nothing needs attention")).toBeVisible();
});

test("Needs attention: heavy traffic predicted on the remaining path, and clears", async ({ page }) => {
  await page.goto("/ops");
  await ready(page);
  const heavy = (h15: string, h30: string) => crafted((s) => { s.traffic.edges.push({ edge: "wp-lake-wales->wp-haines-city", now: "low", in_15_min: h15, in_30_min: h30 }); });
  b.push(heavy("heavy", "heavy"));
  await expect(attention(page).getByTestId("attention-item")).toHaveText("DEMO1: heavy traffic predicted on Haines City (US-27) to Lake Wales (US-27/SR-60) in 15 min");
  b.push(heavy("low", "heavy"));
  await expect(attention(page).getByTestId("attention-item")).toContainText("in 30 min");
  b.push(heavy("moderate", "moderate"));
  await expect(attention(page).getByText("Nothing needs attention")).toBeVisible();
});

test("Needs attention: demo flight failures from /readyz", async ({ page }) => {
  b.readyz = { ...READYZ_OK, demo_flight_failures: 2 };
  await page.goto("/ops");
  await expect(attention(page).getByTestId("attention-item")).toHaveText("2 demo flights failed to simulate");
  await expect(attention(page)).toContainText("Needs attention (1)");
});

test("Congestion hotspots: heavy corridors per horizon with the number of active flights using them", async ({ page }) => {
  await page.goto("/ops");
  await ready(page);
  const used = "wp-haines-city->wp-lake-wales"; // on DEMO1's path
  b.push(crafted((s) => {
    s.traffic.edges = [
      { edge: used, now: "heavy", in_15_min: "moderate", in_30_min: "low" },
      { edge: "wp-lakeland->wp-bartow", now: "heavy", in_15_min: "heavy", in_30_min: "moderate" },
      { edge: "wp-auburndale->wp-lakeland", now: "moderate", in_15_min: "low", in_30_min: "low" },
    ];
  }));
  const now = page.getByTestId("hotspots-now").getByTestId("hotspot");
  await expect(now).toHaveCount(2); // heavy only: the moderate one is left out
  await expect(now.filter({ hasText: "Haines City (US-27) to Lake Wales (US-27/SR-60)" })).toContainText("1 flight");
  await expect(now.filter({ hasText: "Lakeland" })).toContainText("0 flights");
  const in15 = page.getByTestId("hotspots-in_15_min").getByTestId("hotspot");
  await expect(in15).toHaveCount(1);
  await expect(in15).toContainText("Heavy");
  // none heavy at +30: the moderate corridors are listed instead
  const in30 = page.getByTestId("hotspots-in_30_min").getByTestId("hotspot");
  await expect(in30).toHaveCount(1);
  await expect(in30).toContainText("Moderate");
});

test("Flights board: row content, Late and On time, sorted by AI-predicted arrival", async ({ page }) => {
  await page.goto("/ops");
  await ready(page);
  await expect(page.getByTestId("board-row")).toHaveCount(1);
  let row = page.getByTestId("board-row").first();
  const base: any = snapshot(0);
  const f0 = base.flights[0];
  await expect(row).toContainText("DEMO1");
  await expect(row.getByTestId("board-route")).toHaveText("Lakeland Linder Intl Airport to Orlando Executive Airport");
  await expect(row.getByTestId("board-status")).toHaveText("Flying");
  await expect(row.getByTestId("board-predicted")).toHaveText(`${await clock(page, f0.predicted_eta)} (likely ${await clock(page, f0.predicted_p10)} to ${await clock(page, f0.predicted_p90)})`);
  await expect(row.getByTestId("board-live")).toHaveText(await clock(page, f0.live_eta));
  await expect(row.getByTestId("board-late")).toHaveText("On time");
  await expect(row.getByTestId("board-congestion")).toHaveText("n/a"); // no forecast row on its path
  b.push(crafted((s) => { s.traffic.edges.push({ edge: "wp-haines-city->wp-lake-wales", now: "low", in_15_min: "low", in_30_min: "moderate" }, { edge: "wp-lake-wales->ev-orl", now: "low", in_15_min: "low", in_30_min: "low" }); }));
  await expect(row.getByTestId("board-congestion")).toHaveText("Moderate");

  // a second, planned flight that arrives earlier and is late; the first stays on time
  b.push(crafted((s) => {
    const eta = shiftSec(f0.predicted_eta, -300);
    s.flights.push({ id: "c0ffee00-1234-4abc-8def-0123456789ac", aircraft_id: "demo-02", path: ["ev-orl", "wp-lake-wales", "ev-lal"], origin: "ev-orl", destination: "ev-lal", predicted_eta: eta, predicted_p10: shiftSec(eta, -60), predicted_p90: shiftSec(eta, 90), live_eta: shiftSec(eta, 11 * 60) });
  }));
  await expect(page.getByTestId("board-row")).toHaveCount(2);
  row = page.getByTestId("board-row").first();
  await expect(row).toContainText("DEMO2");
  await expect(row.getByTestId("board-status")).toHaveText("Planned");
  await expect(row.getByTestId("board-route")).toHaveText("Orlando Executive Airport to Lakeland Linder Intl Airport");
  await expect(row.getByTestId("board-late")).toHaveText("+11 min");
  await expect(page.getByTestId("board-row").nth(1).getByTestId("board-late")).toHaveText("On time");

  b.push(crafted((s) => { s.flights = []; }));
  await expect(page.getByTestId("board-empty")).toHaveText("No active flights");
});

test("screenshots: Operations and Demo at 1440 and 375, no horizontal scroll", async ({ page }) => {
  const OUT = resolve(import.meta.dirname, "../../.work/keep/ops-console");
  await page.goto("/ops");
  await ready(page);
  b.push(crafted((s) => {
    s.flights[0].live_eta = shiftSec(s.flights[0].predicted_eta, 7 * 60);
    s.aircraft[2].last_seen = shiftSec(s.server_time, -45);
    s.traffic.edges.push({ edge: "wp-haines-city->wp-lake-wales", now: "moderate", in_15_min: "heavy", in_30_min: "heavy" });
    const eta = shiftSec(s.flights[0].predicted_eta, -300);
    s.flights.push({ id: "c0ffee00-1234-4abc-8def-0123456789ac", aircraft_id: "demo-02", path: ["ev-orl", "wp-lake-wales", "ev-lal"], origin: "ev-orl", destination: "ev-lal", predicted_eta: eta, predicted_p10: shiftSec(eta, -60), predicted_p90: shiftSec(eta, 90), live_eta: shiftSec(eta, 20) });
  }));
  await expect(page.getByTestId("board-row")).toHaveCount(2);
  for (const [w, h] of [[1440, 900], [375, 740]] as const) {
    await page.setViewportSize({ width: w, height: h });
    for (const [path, name] of [["/ops", "operations"], ["/ops/demo", "demo"]] as const) {
      if (new URL(page.url()).pathname !== path) {
        await page.getByRole("navigation", { name: "Views" }).getByRole("link", { name: path === "/ops" ? "Operations" : "Demo" }).click();
        await expect(page).toHaveURL(new RegExp(`${path}$`));
      }
      if (path === "/ops") await ready(page);
      else await expect(page.getByTestId("eval-panel")).toContainText("Per scenario");
      await page.waitForTimeout(400);
      expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth), `no horizontal scroll ${name} ${w}`).toBeLessThanOrEqual(0);
      await page.screenshot({ path: `${OUT}/${name}-${w}.png`, fullPage: w < 600 });
    }
  }
});
