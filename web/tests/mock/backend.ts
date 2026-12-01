/**
 * Mock backend for the Playwright tests: route interception for every /api call plus a mock `/ws/live` socket.
 * Fixtures come from the frozen v5 examples in `contracts/examples/` and the committed network. No credentials: any
 * password is accepted except the fixed sentinel `WRONG_PASSWORD` (401) and `LIMITED_PASSWORD` (429).
 */
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import type { Page, Route, WebSocketRoute } from "@playwright/test";
import { ACCURACY, aircraftRows, DISCLAIMER, READYZ_OK, SCENARIOS, type AircraftRow, type Disclaimer, type EvalBody, type Readyz } from "./shapes.ts";

/** The committed eval result, copied verbatim from backend/eval-results/eval.json (the canonical `/api/eval` body). */
export const EVAL = JSON.parse(readFileSync(resolve(import.meta.dirname, "eval.json"), "utf8")) as EvalBody;

const REPO = resolve(import.meta.dirname, "../../..");
const readJson = (p: string) => JSON.parse(readFileSync(resolve(REPO, p), "utf8"));

export const WRONG_PASSWORD = "wrong";
export const LIMITED_PASSWORD = "slow-down";

/** The committed network, with `destination: true` on the eVTOL sites (what the real `/api/network` is assumed to add). */
function loadNetwork() {
  const net = readJson("airspace/central-fl-v1.geojson");
  for (const f of net.features) {
    const p = f.properties;
    if (f.geometry.type === "Point") p.destination = Array.isArray(p.serves) && p.serves.includes("passenger") && (p.types ?? []).includes("evtol");
  }
  return net;
}
export const NETWORK = loadNetwork();
const corridors = NETWORK.features.filter((f: any) => f.properties.kind === "corridor");

const liveExample = readJson("contracts/examples/live-snapshot/valid/basic.json");
const resultExample = readJson("contracts/examples/live-snapshot/valid/with-flight-result.json");
export const FLIGHT_RESULT = resultExample.flight_results[0];

/** Six real corridors with a visible now / +15 / +30 pattern. */
export function trafficEdges() {
  const levels = [
    ["heavy", "heavy", "moderate"],
    ["low", "heavy", "heavy"],
    ["moderate", "low", "low"],
    ["low", "moderate", "moderate"],
    ["low", "low", "low"],
    ["moderate", "heavy", "low"],
  ];
  return levels.map(([now, in15, in30], i) => {
    const p = corridors[i * 2].properties;
    return { edge: `${p.from}->${p.to}`, now, in_15_min: in15, in_30_min: in30 };
  });
}

/** A valid live snapshot; `step` moves the aircraft so tests can see them move. */
export function snapshot(step = 0, extra: Record<string, unknown> = {}) {
  const s = structuredClone(liveExample);
  s.aircraft = s.aircraft.map((a: any, i: number) => (a.status === "flying" ? { ...a, lon: a.lon + step * 0.05, lat: a.lat + step * 0.01 * (i + 1) } : a));
  s.traffic.edges = trafficEdges();
  // the fixed `live-snapshot.flights[]` interface: origin, destination, p10/p90 and live_eta (the examples may predate it)
  s.flights = s.flights.map((f: any) => {
    const eta = new Date(f.predicted_eta).getTime();
    return {
      origin: f.path[0],
      destination: f.path[f.path.length - 1],
      predicted_p10: new Date(eta - 60_000).toISOString(),
      predicted_p90: new Date(eta + 90_000).toISOString(),
      live_eta: new Date(eta + 30_000).toISOString(),
      ...f,
    };
  });
  return { ...s, ...extra };
}

export interface BackendOptions {
  /** Let `/basemap/*` through to the preview server (nicer screenshots). Default: 404 so the plain-background fallback is used. */
  basemap?: boolean;
  session?: boolean;
  ackVersion?: string | null;
}

export class MockBackend {
  session: boolean;
  ackVersion: string | null;
  disclaimer: Disclaimer = structuredClone(DISCLAIMER);
  readyz: Readyz | null = structuredClone(READYZ_OK);
  aircraft: AircraftRow[] = aircraftRows();
  scenarioPuts: unknown[] = [];
  rotateCalls: string[] = [];
  ackPosts: unknown[] = [];
  loginPosts: number = 0;
  current = SCENARIOS.current;
  sockets: WebSocketRoute[] = [];
  /** While true, new `/ws/live` connections are closed straight away (an outage). */
  refuse = false;
  /** Body of `/api/eval`: the real `eval.json` copy by default; set `evalFails` to make the endpoint answer 500. */
  evalBody: EvalBody = EVAL;
  evalFails = false;
  last: unknown = snapshot(0);

  constructor(opts: BackendOptions = {}) {
    this.session = opts.session ?? false;
    this.ackVersion = opts.ackVersion ?? null;
    this.opts = opts;
  }
  private opts: BackendOptions;

  private me() {
    return { username: "Judge", name: "Judge", expires_at: "2026-11-25T00:00:00Z", disclaimer_ack_version: this.ackVersion };
  }

  async install(page: Page): Promise<void> {
    await page.route(/\/basemap\//, (r) => (this.opts.basemap ? r.continue() : r.fulfill({ status: 404, body: "not found" })));
    await page.route(/\/readyz$/, (r) => (this.readyz ? json(r, 200, this.readyz) : json(r, 503, { detail: "down" })));
    await page.route(/\/api\//, (r) => this.handle(r));
    await page.routeWebSocket(/\/ws\/live$/, (ws) => {
      if (this.refuse) {
        ws.close({ code: 1011, reason: "mock outage" });
        return;
      }
      if (!this.session) {
        ws.close({ code: 1008, reason: "unauthorized" });
        return;
      }
      this.sockets.push(ws);
      ws.send(envelope(this.last));
    });
  }

  /** Send a snapshot to every connected socket (and to any socket that connects later). */
  push(s: unknown): void {
    this.last = s;
    for (const ws of this.sockets) ws.send(envelope(s));
  }

  /** Send a heartbeat like the real backend does every few seconds. */
  heartbeat(): void {
    for (const ws of this.sockets) ws.send(JSON.stringify({ type: "heartbeat", payload: { t: new Date().toISOString() } }));
  }

  /** Close every socket from the server side (a dropped connection). */
  drop(): void {
    const all = this.sockets;
    this.sockets = [];
    for (const ws of all) ws.close({ code: 1006, reason: "mock drop" });
  }

  private async handle(route: Route): Promise<void> {
    const req = route.request();
    const url = new URL(req.url());
    const path = url.pathname;
    const method = req.method();
    const body = () => {
      try {
        return req.postDataJSON();
      } catch {
        return {};
      }
    };
    const needOps = () => {
      if (!this.session) {
        void json(route, 401, { detail: "not_authenticated" });
        return false;
      }
      return true;
    };

    if (path === "/api/disclaimer") return json(route, 200, this.disclaimer);
    if (path === "/api/auth/login" && method === "POST") {
      this.loginPosts += 1;
      const pw = (body() as { password?: string }).password;
      if (pw === LIMITED_PASSWORD) return json(route, 429, { detail: "too_many_attempts" });
      if (pw === WRONG_PASSWORD) return json(route, 401, { detail: "invalid_login" });
      this.session = true;
      return json(route, 200, this.me());
    }
    if (path === "/api/auth/logout") {
      this.session = false;
      this.ackVersion = null;
      return json(route, 200, { ok: true });
    }
    if (path === "/api/auth/me") return this.session ? json(route, 200, this.me()) : json(route, 401, { detail: "not_authenticated" });
    if (path === "/api/auth/ack" && method === "POST") {
      if (!needOps()) return;
      const b = body() as { version?: string };
      this.ackPosts.push(b);
      this.ackVersion = b.version ?? null;
      return json(route, 200, this.me());
    }
    if (path === "/api/pilot/me") return json(route, 401, { detail: "not_paired" });
    if (!needOps()) return;
    if (path === "/api/network") return json(route, 200, NETWORK);
    if (path === "/api/aircraft") return json(route, 200, this.aircraft);
    const qr = /^\/api\/aircraft\/([^/]+)\/qr$/.exec(path);
    if (qr && qr[1]!.startsWith("unit-")) return json(route, 409, { detail: "code_not_recoverable" });
    if (qr) return route.fulfill({ status: 200, contentType: "image/svg+xml", headers: { "Cache-Control": "no-store" }, body: fakeQr(qr[1]!) });
    const rot = /^\/api\/aircraft\/([^/]+)\/rotate-code$/.exec(path);
    if (rot && method === "POST") {
      this.rotateCalls.push(rot[1]!);
      return json(route, 200, { ok: true });
    }
    if (path === "/api/scenarios") return json(route, 200, { ...SCENARIOS, current: this.current });
    if (path === "/api/scenario" && method === "PUT") {
      const b = body() as { name?: string };
      this.scenarioPuts.push(b);
      this.current = b.name ?? this.current;
      return json(route, 200, { scenario: this.current, state: "running" });
    }
    if (path === "/api/predictions/accuracy") return json(route, 200, ACCURACY);
    if (path === "/api/eval") return this.evalFails ? json(route, 500, { detail: "eval unavailable" }) : json(route, 200, this.evalBody);
    return json(route, 404, { detail: `mock: no handler for ${method} ${path}` });
  }
}

/** The real `/ws/live` wraps every snapshot as {type, payload}. */
function envelope(snapshot: unknown): string {
  return JSON.stringify({ type: "snapshot", payload: snapshot });
}

function json(route: Route, status: number, body: unknown) {
  return route.fulfill({ status, contentType: "application/json", body: JSON.stringify(body) });
}

/** A scannable-looking placeholder (not a real QR code: the real one is the backend's SVG). */
function fakeQr(seed: string): string {
  let h = 0;
  for (const ch of seed) h = (h * 31 + ch.charCodeAt(0)) >>> 0;
  const cells: string[] = [];
  const n = 21;
  for (let y = 0; y < n; y++)
    for (let x = 0; x < n; x++) {
      h = (h * 1664525 + 1013904223) >>> 0;
      const finder = (x < 7 && y < 7) || (x >= n - 7 && y < 7) || (x < 7 && y >= n - 7);
      if (finder ? x % 6 === 0 || y % 6 === 0 || (x % 6 > 1 && x % 6 < 5 && y % 6 > 1 && y % 6 < 5) || (x >= n - 7 && (x - (n - 7)) % 6 === 0) || (y >= n - 7 && (y - (n - 7)) % 6 === 0) : h >>> 29 > 3) cells.push(`<rect x="${x}" y="${y}" width="1" height="1"/>`);
    }
  return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="-1 -1 ${n + 2} ${n + 2}" shape-rendering="crispEdges"><rect x="-1" y="-1" width="${n + 2}" height="${n + 2}" fill="#fff"/>${cells.join("")}</svg>`;
}

/** Wait until the map has loaded its overlay sources, then read a GeoJSON source's data. */
export async function sourceData(page: Page, id: string): Promise<any> {
  return page.evaluate(async (sid) => {
    const m = (window as any).__map;
    const src = m?.getSource(sid);
    return src ? await src.getData() : null;
  }, id);
}
