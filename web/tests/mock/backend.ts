/**
 * Mock backend for the Playwright tests (Ops pages): route interception for the /api calls the Ops pages make.
 * Fixtures: the committed network (the pilot mock reuses it). No credentials: any
 * password is accepted except the fixed sentinel `WRONG_PASSWORD` (401) and `LIMITED_PASSWORD` (429).
 */
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import type { Page, Route } from "@playwright/test";
import { aircraftRows, DISCLAIMER, READYZ_OK, SCENARIOS, type AircraftRow, type Disclaimer, type Readyz } from "./shapes.ts";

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
  /** Every request path the page made under /api, in order (tests assert that the removed views make none). */
  seen: string[] = [];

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
  }

  private async handle(route: Route): Promise<void> {
    const req = route.request();
    const url = new URL(req.url());
    const path = url.pathname;
    const method = req.method();
    this.seen.push(`${method} ${path}`);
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
    return json(route, 404, { detail: `mock: no handler for ${method} ${path}` });
  }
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
