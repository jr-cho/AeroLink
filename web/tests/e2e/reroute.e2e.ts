/**
 * The reroute lifecycle on the real stack (U4). Proposals come from the test-only hook (scripts/e2e.sh switches
 * AEROLINK_TEST_HOOKS=1 on for the run only): POST /api/ops/test/propose-reroute/{flight_id} runs the REAL engine path for
 * one flight, skipping only the congestion gate, and marks the record trigger "test". Everything after that is real:
 *
 *  - simulated pilot (source sim): Approve in Ops -> "Accepted by simulated pilot" or "Declined by simulated pilot" within the
 *    simulated pilot's own 5 to 20 s, a record tagged simulated, the flight changed only when accepted;
 *  - the test unit's phone (source aircraft): Approve -> the pilot card -> Accept -> the route switches on the pilot and on
 *    Ops with a record on both; then a second proposal: Decline -> the route stays and Ops records the decline;
 *  - a proposal nobody answers lapses 180 s after it was made;
 *  - requirement_change is null or {from, to} exactly as the contract says, in REST and in the /ws/ops stream, and the
 *    Ops and pilot cards show it only when it is not null.
 * The natural (no hook) proposal is checked in scripts/e2e_check.py (check 20, demo_congestion).
 * If the engine finds no alternative for a flight (409) the test tries the next flight until E2E_REROUTE_WINDOW_S.
 */
import { devices, expect, test, type Browser, type Page } from "@playwright/test";
import { OPS_PASS, OPS_USER, SHOT, UNIT, dismissOpsNotice, expectPlainText, operatorApi, provision, psql, sleep, startUnit, toIdleScreen, type FakeUnit } from "./helpers.ts";

const WINDOW_S = Number(process.env.E2E_REROUTE_WINDOW_S ?? 600);
const REQ_LABEL: Record<string, string> = { none: "No ATC", contact_tower: "Contact tower", contact_approach: "Contact approach", clearance: "Clearance needed" };
const BASE = process.env.E2E_BASE ?? "http://localhost";

let unit: FakeUnit | undefined;
test.afterEach(() => { unit?.kill(); unit = undefined; });

interface Reroute { id: string; flight_id: string; aircraft_id: string; source: string; simulated: boolean; status: string; trigger: string; requirement_change: { from: string; to: string } | null; current: any; proposed: any; created_at: string; expires_at: string; events: any[] }

/** The proposed path starts at the aircraft's next node, so the flight's whole path must end with it. */
const endsWith = (full: string[], tail: string[]) => full.length >= tail.length && tail.every((n, i) => full[full.length - tail.length + i] === n);

async function signIn(page: Page) {
  await page.goto("/ops");
  await expect(page).toHaveURL(/\/login/);
  await page.fill("#username", OPS_USER);
  await page.fill("#password", OPS_PASS);
  await page.click("#signin");
  await expect(page).toHaveURL(/\/ops$/, { timeout: 30_000 });
  await expect(page.locator("#map canvas")).toBeVisible({ timeout: 30_000 });
  await dismissOpsNotice(page);
}

async function phoneFor(browser: Browser) {
  const { defaultBrowserType: _ignored, ...iphone } = devices["iPhone 15"];
  const ctx = await browser.newContext({ ...iphone, ignoreHTTPSErrors: true, baseURL: BASE });
  const page = await ctx.newPage();
  const code = provision("passenger");
  await page.goto(`/device/${UNIT}?code=${code}`);
  await toIdleScreen(page);
  if (await page.locator("#ai-ok").isVisible({ timeout: 8000 }).catch(() => false)) await page.click("#ai-ok");
  await expect(page.locator("#dest-search")).toBeEnabled({ timeout: 30_000 });
  return { ctx, page };
}

/** The pilot's own flow over HTTP (what the phone does) so the unit has an active flight that can be rerouted. */
async function planFlight(page: Page) {
  const rid = crypto.randomUUID();
  const resp = await (await page.request.post(`/api/devices/${UNIT}/route-request`, { data: { destination: "ev-orl", request_id: rid } })).json();
  const sel = await page.request.post(`/api/devices/${UNIT}/route-selection`, { data: { request_id: rid, route_id: resp.routes[0].route_id } });
  expect(sel.status()).toBe(200);
}

test("[18] reroute lifecycle via the test hook: Ops card, Approve, simulated pilot answer, phone Accept and Decline, 180 s expiry", async ({ browser }) => {
  test.setTimeout((WINDOW_S + 600) * 1000);
  const ops = await operatorApi();
  const opsCtx = await browser.newContext({ viewport: { width: 1440, height: 900 }, ignoreHTTPSErrors: true, baseURL: BASE });
  const opsPage = await opsCtx.newPage();
  const frames: { type: string; payload: any }[] = [];
  opsPage.on("websocket", (ws) => { if (ws.url().includes("/ws/ops")) ws.on("framereceived", (f) => { try { frames.push(JSON.parse(String(f.payload))); } catch { /* not JSON */ } }); });
  await signIn(opsPage);
  unit = startUnit();
  const { ctx: phoneCtx, page: phone } = await phoneFor(browser);
  await planFlight(phone);

  const done = { expiry: false, sim: false, accept: false, decline: false };
  const notes: string[] = [];
  const refusals: string[] = [];
  let expiring: Reroute | undefined;

  const all = async (): Promise<Reroute[]> => (await (await ops.get("/api/ops/reroutes?status=proposed,approved,acknowledged,unable,dismissed,expired")).json()).reroutes;
  const byId = async (id: string): Promise<Reroute> => (await all()).find((r) => r.id === id)!;
  const flights = async (): Promise<any[]> => (await (await ops.get("/api/ops/routes")).json());

  /** The hook, for one flight: the Reroute, or null with the engine's reason (409 no_alternative and so on). */
  const propose = async (flightId: string): Promise<Reroute | null> => {
    const r = await ops.post(`/api/ops/test/propose-reroute/${flightId}`);
    if (r.status() === 200) return r.json();
    refusals.push(`${flightId.slice(0, 8)}: ${r.status()} ${(await r.text()).slice(0, 80)}`);
    return null;
  };
  /** A flight that can take a proposal now: active, not already holding an open one. */
  const candidates = async (kind: "sim" | "unit"): Promise<any[]> => {
    const open = new Set((await all()).filter((r) => r.status === "proposed" || r.status === "approved").map((r) => r.flight_id));
    return (await flights()).filter((f) => (f.status === "active" || (kind === "unit" && f.status === "off_route")) && !open.has(f.flight_id) && (kind === "unit" ? f.aircraft_id === UNIT : f.source === "sim"));
  };
  const make = async (kind: "sim" | "unit"): Promise<Reroute | null> => {
    for (const f of await candidates(kind)) { const rr = await propose(f.flight_id); if (rr) return rr; }
    return null;
  };

  const checkShape = async (rr: Reroute) => {
    const row = await byId(rr.id);
    expect(row.trigger, "the hook marks its record as a test").toBe("test");
    expect(row, "requirement_change is part of every reroute").toHaveProperty("requirement_change");
    expect(row.current?.atc?.requirement, "current.atc.requirement is there").toBeTruthy();
    expect(row.proposed?.atc?.requirement).toBeTruthy();
    expect(row.proposed.path, "only a different route is ever proposed").not.toEqual(row.current.path);
    expect(row.simulated, "simulated is true exactly for source sim").toBe(row.source === "sim");
    const life = (Date.parse(row.expires_at) - Date.parse(row.created_at)) / 1000;
    expect(Math.abs(life - 180), `a proposal is valid for 180 s (got ${life})`).toBeLessThan(2);
    const rc = row.requirement_change;
    if (rc) {
      expect(rc.from).not.toBe(rc.to);
      expect(rc.from).toBe(row.current.atc.requirement);
      expect(rc.to).toBe(row.proposed.atc.requirement);
    } else expect(row.current.atc.requirement, "null means the same requirement on both sides").toBe(row.proposed.atc.requirement);
    await expect.poll(() => frames.filter((x) => x.type === "reroute" && x.payload?.id === rr.id).length, { timeout: 15_000, message: `the /ws/ops stream carried reroute ${rr.id}` }).toBeGreaterThan(0);
    for (const m of frames.filter((x) => x.type === "reroute" && x.payload?.id === rr.id).map((x) => x.payload)) {
      expect(m.requirement_change ?? null, "the WebSocket carries the same requirement_change").toEqual(rc);
      expect(m.trigger).toBe("test");
    }
    return row;
  };
  const card = (id: string) => opsPage.locator(`.rr-card[data-reroute="${id}"]`);
  const showCard = async (rr: Reroute) => {
    if (!(await card(rr.id).isVisible().catch(() => false))) await opsPage.locator('[data-filter="reroutes"]').click();
    await expect(card(rr.id)).toBeVisible({ timeout: 30_000 });
    await expect(card(rr.id).locator(".rr-title .tag"), "a test proposal is labelled Test, never AI").toHaveText("Test");
    if (rr.requirement_change) await expect(opsPage.locator(`#rr-req-${rr.id}`)).toHaveText(`Airspace requirement changes from ${REQ_LABEL[rr.requirement_change.from]} to ${REQ_LABEL[rr.requirement_change.to]}.`);
    else await expect(opsPage.locator(`#rr-req-${rr.id}`)).toHaveCount(0);
  };

  const simRole = async (rr: Reroute) => {
    const row = await checkShape(rr);
    await showCard(row);
    await expect(card(rr.id)).toContainText("Simulated pilot");
    await expectPlainText(opsPage, `Ops with reroute ${rr.id}`);
    await opsPage.screenshot({ path: `${SHOT}/reroute-01-ops-proposal.png` });
    await opsPage.locator(`[data-rr-approve="${rr.id}"]`).click();
    await expect(card(rr.id).locator(".rr-title")).toContainText("Confirm by radio.", { timeout: 30_000 });
    await expect(opsPage.locator(`#rr-status-${rr.id}`)).toContainText(/^(Accepted|Declined) by simulated pilot/, { timeout: 90_000 });
    const text = ((await opsPage.locator(`#rr-status-${rr.id}`).textContent()) ?? "").replace(/\s+/g, " ").trim();
    await opsPage.screenshot({ path: `${SHOT}/reroute-02-ops-sim-answer.png` });
    const after = await byId(rr.id);
    const answer = after.events.find((e: any) => e.kind === "acknowledged" || e.kind === "unable");
    expect(answer, "the answer is in the record").toBeTruthy();
    expect(answer.simulated, "the answer is tagged simulated").toBe(true);
    expect(answer.by).toBe("simulated pilot");
    expect(psql(`select count(*) from events where kind='reroute' and aircraft_id='${rr.aircraft_id}' and detail->>'reroute_id'='${rr.id}' and detail->>'simulated'='true'`), "the event log says simulated").not.toBe("0");
    const flight = (await flights()).find((r: any) => r.flight_id === rr.flight_id);
    if (flight) {
      if (after.status === "acknowledged") expect(endsWith(flight.path, rr.proposed.path), "accepted: the flight is on the proposed route").toBe(true);
      else expect(flight.path, "declined: the route stays").toEqual(rr.current.path);
    }
    notes.push(`sim ${rr.id}: ${text}`);
  };

  const unitRole = async (rr: Reroute, accept: boolean) => {
    const row = await checkShape(rr);
    await showCard(row);
    await opsPage.locator(`[data-rr-approve="${rr.id}"]`).click();
    await expect(phone.locator("#reroute")).toBeVisible({ timeout: 30_000 });
    await expect(phone.locator("#reroute")).toContainText("Ops reroute (advisory)");
    await expect(phone.locator("#rr-reason-text, .rr-reason-text").first()).toContainText("Test proposal:");
    if (row.requirement_change) await expect(phone.locator("#rr-req")).toHaveText(`Changes your airspace requirement from ${REQ_LABEL[row.requirement_change.from]} to ${REQ_LABEL[row.requirement_change.to]}.`);
    else await expect(phone.locator("#rr-req")).toHaveCount(0);
    await expectPlainText(phone, "the pilot's reroute card");
    await phone.screenshot({ path: `${SHOT}/reroute-03-pilot-card-${accept ? "accept" : "decline"}.png` });
    await phone.locator(accept ? "#rr-ack" : "#rr-unable").evaluate((b) => (b as HTMLButtonElement).click());
    await expect(phone.locator("#reroute")).toHaveCount(0, { timeout: 30_000 });
    const dev = await (await phone.request.get(`/api/devices/${UNIT}`)).json();
    expect(dev.current_flight?.route_id, accept ? "accepted: the pilot's flight is on the proposed route" : "declined: the route stays").toBe(accept ? rr.proposed.route_id : rr.current.route_id);
    await expect(opsPage.locator(`#rr-status-${rr.id}`)).toContainText(accept ? "Accepted by pilot" : "Declined by pilot", { timeout: 30_000 });
    const after = await byId(rr.id);
    const answer = after.events.find((e: any) => e.kind === (accept ? "acknowledged" : "unable"));
    expect(answer?.by).toBe(`pilot ${UNIT}`);
    expect(answer?.simulated, "a real pilot's answer is not tagged simulated").toBeUndefined();
    const flight = (await flights()).find((r: any) => r.aircraft_id === UNIT);
    if (accept) expect(endsWith(flight?.path ?? [], rr.proposed.path), "Ops shows the new route").toBe(true);
    else expect(flight?.path, "Ops still shows the old route").toEqual(rr.current.path);
    await opsPage.screenshot({ path: `${SHOT}/reroute-04-ops-pilot-${accept ? "accept" : "decline"}.png` });
    notes.push(`unit ${rr.id}: ${accept ? "Accept, pilot route switched" : "Decline, route kept"}, Ops record by ${answer?.by}`);
  };

  const t0 = Date.now();
  while (Date.now() - t0 < WINDOW_S * 1000 && !(done.expiry && done.sim && done.accept && done.decline)) {
    // 1. an unanswered proposal, started first because it needs 180 s
    if (!done.expiry && !expiring) {
      const rr = (await make("sim")) ?? (done.accept && done.decline ? await make("unit") : null); // a sim flight, so the unit's own flight stays free
      if (rr) { expiring = await checkShape(rr); notes.push(`left ${rr.id} (${rr.aircraft_id}) unanswered for the 180 s expiry`); }
    }
    if (expiring && !done.expiry) {
      const cur = await byId(expiring.id);
      if (cur.status === "expired") {
        const lapsed = (Date.parse(cur.events.find((e: any) => e.kind === "expired")?.at ?? "") - Date.parse(expiring.created_at)) / 1000;
        expect(lapsed, `it lapsed about 180 s after creation (got ${lapsed})`).toBeGreaterThan(170);
        expect(lapsed).toBeLessThan(215);
        notes.push(`${expiring.id} expired after ${lapsed.toFixed(0)} s`);
        done.expiry = true;
      } else if (cur.status !== "proposed") { done.expiry = true; notes.push(`${expiring.id} ended as ${cur.status} before the 180 s`); }
    }
    // 2. the answered paths, one at a time
    // the unit's own flight first: its fake unit is only on route (and so rerouteable) for a while after the plan
    if (!done.accept) { const rr = await make("unit"); if (rr) { await unitRole(rr, true); done.accept = true; } }
    else if (!done.decline) { const rr = await make("unit"); if (rr) { await unitRole(rr, false); done.decline = true; } }
    else if (!done.sim) { const rr = await make("sim"); if (rr) { await simRole(rr); done.sim = true; } }
    await sleep(4000);
  }
  await phoneCtx.close();
  await opsCtx.close();
  await ops.dispose();
  test.info().annotations.push({ type: "reroutes", description: `${notes.join("; ")}; done ${JSON.stringify(done)}; engine refusals: ${refusals.slice(0, 4).join(" | ") || "none"}` });
  expect(done, `every path was driven (engine refusals: ${refusals.slice(0, 6).join(" | ")})`).toEqual({ expiry: true, sim: true, accept: true, decline: true });
});
