/**
 * Mock backend for the Pilot view: every pilot endpoint (EPIC-04's API table) plus a mock `/ws/pilot` socket that sends
 * `{type, payload}` envelopes. Texts and ids are test fixtures only; no credential exists anywhere in this file.
 */
import { resolve } from "node:path";
import type { Page, Route, WebSocketRoute } from "@playwright/test";
import type { Flight, FlightResult, LiveAircraft, PilotSnapshot, RerouteOffer, RouteOption, RouteResponse, SegmentCongestion, TrafficLevel } from "../src/api/types.ts";
import { NETWORK } from "./mock/backend.ts";
import { DISCLAIMER, DISCLAIMER_VERSION, type Disclaimer, type PilotMe } from "./mock/shapes.ts";

export const PILOT_SHOTS = resolve(import.meta.dirname, "../../.work/e2e-results/EPIC-07");

/** The only code the mock accepts (after the backend-style normalising: case, spaces and dashes ignored). */
export const GOOD_CODE = "GOODCODE01";
/** A code that makes the mock answer 429. */
export const LIMITED_CODE = "SLOWDOWN01";
export const AIRCRAFT_ID = "demo-01";
export const CALLSIGN = "DEMO01";

const coord = new Map<string, [number, number]>();
for (const f of NETWORK.features) if (f.geometry.type === "Point") coord.set(f.properties.id, f.geometry.coordinates);

export const PATH_SHORTEST = ["ev-lal", "wp-lakeland", "wp-auburndale", "wp-i4-us27", "wp-kissimmee", "wp-orlando", "ev-orl"];
export const PATH_AI = ["ev-lal", "wp-lakeland", "wp-bartow", "wp-lake-wales", "wp-haines-city", "wp-i4-us27", "wp-kissimmee", "wp-orlando", "ev-orl"];
export const PATH_THIRD = ["ev-lal", "wp-lakeland", "wp-plant-city", "wp-i4-i75", "wp-downtown-tampa", "wp-brandon", "wp-mulberry", "wp-bartow", "wp-lake-wales", "wp-haines-city", "wp-i4-us27", "wp-kissimmee", "wp-orlando", "ev-orl"];

export const T0 = Date.parse("2026-11-24T12:30:00Z");
const iso = (ms: number) => new Date(ms).toISOString().replace(".000Z", "Z");

export const OPT_AI = "11111111-1111-4111-8111-111111111111";
export const OPT_SHORT = "22222222-2222-4222-8222-222222222222";
export const OPT_THIRD = "33333333-3333-4333-8333-333333333333";

interface OptionSpec {
  id: string;
  path: string[];
  recommended: boolean;
  shortest: boolean;
  travel_time_s: number;
  penalty: number;
  levels: TrafficLevel[];
  explanation: string;
}

export function segmentsFor(path: string[], levels: TrafficLevel[]): SegmentCongestion[] {
  return path.slice(0, -1).map((from, i) => ({ from, to: path[i + 1]!, enter_at: iso(T0 + i * 150_000), level: levels[i % levels.length]!, expected_aircraft: 0.2 + i * 0.3 }));
}

export function makeOption(s: OptionSpec): RouteOption {
  const lambda = 600;
  return {
    option_id: s.id,
    is_recommended: s.recommended,
    is_shortest: s.shortest,
    distance_m: 60_000 + s.path.length * 4_000,
    path: s.path,
    waypoints: s.path.map((n) => [coord.get(n)![1], coord.get(n)![0], 300]),
    eta: { time: iso(T0 + s.travel_time_s * 1000), p10: iso(T0 + (s.travel_time_s - 90) * 1000), p90: iso(T0 + (s.travel_time_s + 150) * 1000) },
    cost: { travel_time_s: s.travel_time_s, congestion_penalty: s.penalty, lambda, total: s.travel_time_s + lambda * s.penalty },
    segments: segmentsFor(s.path, s.levels),
    explanation: s.explanation,
  };
}

export const EXPLANATION = "Recommended: about 25 min to Orlando Executive. It takes 2 min longer than the shortest path but avoids predicted heavy traffic at Auburndale.";

/** Recommended (the AI route) differs from the shortest path; a third option is neither. */
export function twoOptions(): RouteOption[] {
  return [
    makeOption({ id: OPT_AI, path: PATH_AI, recommended: true, shortest: false, travel_time_s: 1500, penalty: 0.05, levels: ["low", "low", "moderate", "low"], explanation: EXPLANATION }),
    makeOption({ id: OPT_SHORT, path: PATH_SHORTEST, recommended: false, shortest: true, travel_time_s: 1380, penalty: 0.8, levels: ["low", "heavy", "heavy", "moderate"], explanation: "Shortest path: heavy traffic is predicted at Auburndale when you reach it." }),
    makeOption({ id: OPT_THIRD, path: PATH_THIRD, recommended: false, shortest: false, travel_time_s: 1900, penalty: 0.1, levels: ["low", "moderate"], explanation: "A longer route." }),
  ];
}

/** The recommended route IS the shortest path. */
export function agreeingOption(): RouteOption[] {
  return [makeOption({ id: OPT_SHORT, path: PATH_SHORTEST, recommended: true, shortest: true, travel_time_s: 1380, penalty: 0.02, levels: ["low"], explanation: "Recommended: the shortest path is also the best route; no heavy traffic is predicted." })];
}

export function routeResponse(req: { request_id: string; aircraft_id: string }, options: RouteOption[], over: Partial<RouteResponse> = {}): RouteResponse {
  return {
    schema_version: "5.0",
    message_id: "6f1c2a4e-8b3d-4c1a-9e2f-0a1b2c3d4e5f",
    request_id: req.request_id,
    aircraft_id: req.aircraft_id,
    status: options.length ? "ok" : "no_route",
    method: "aerolink",
    forecast_time: iso(T0),
    forecaster: "aerolink-gbm",
    degraded: false,
    graph_version: "central-fl-v1",
    constraints_cycle: "2026-10-29",
    reason: null,
    options,
    ...over,
  };
}

export type ResultCase = "ai-vs-shortest" | "shortest-vs-ai" | "both-vs-next-best" | "after-reroute" | "none";

export const OFFER_ID = "7d3f6c1e-2b4a-4c8e-9f10-3a5b6c7d8e90";

/** An in-flight reroute offer for `flightId` (leaves PATH_AI at wp-lakeland): about 8 min sooner. `over` changes any field. */
export function makeOffer(flightId: string, over: Partial<RerouteOffer> = {}): RerouteOffer {
  const path = PATH_SHORTEST; // the flight the tests start is on PATH_AI, so this is a different route
  return {
    offer_id: OFFER_ID,
    flight_id: flightId,
    switch_node: "wp-lakeland",
    path,
    waypoints: path.map((n) => [coord.get(n)![1], coord.get(n)![0], 300] as [number, number, number]),
    current_remaining_s: 1480,
    offered_remaining_s: 1000,
    saving_s: 480,
    reason: "Plant City to I-4/I-75 ahead: aircraft are flying at 40% of normal speed.",
    explanation: "A faster route via Bartow is available: about 8 min sooner.",
    ...over,
  };
}

/** `flight.result` in the final contract shape. `faster`: was the route flown the faster one. */
export function resultFor(faster: boolean, kind: ResultCase = "ai-vs-shortest"): FlightResult {
  const flown = faster ? 1500 : 1620;
  const other = faster ? 1620 : 1500;
  const base = { predicted_arrival: iso(T0 + 1500_000), actual_arrival: iso(T0 + 1560_000), travel_time_s: flown };
  const alt = (role: "shortest" | "recommended" | "next_best" | "original") => ({ role, is_recommended: role === "recommended", is_shortest: role === "shortest", travel_time_s: other, simulated: true as const });
  const both = { alternative_reason: null, difference_s: other - flown };
  switch (kind) {
    case "none":
      return { chosen: { is_recommended: true, is_shortest: false, ...base }, alternative: null, alternative_reason: "no other option can be flown on one charge", difference_s: null };
    case "after-reroute":
      return { chosen: { is_recommended: true, is_shortest: false, ...base }, alternative: alt("original"), ...both };
    case "shortest-vs-ai":
      return { chosen: { is_recommended: false, is_shortest: true, ...base }, alternative: alt("recommended"), ...both };
    case "both-vs-next-best":
      return { chosen: { is_recommended: true, is_shortest: true, ...base }, alternative: alt("next_best"), ...both };
    default:
      return { chosen: { is_recommended: true, is_shortest: false, ...base }, alternative: alt("shortest"), ...both };
  }
}

export function flightOf(option: RouteOption, status: Flight["status"], over: Partial<Flight> = {}): Flight {
  return { schema_version: "5.0", flight_id: "c0ffee00-1234-4abc-8def-0123456789ab", aircraft_id: AIRCRAFT_ID, status, option, predicted_eta: option.eta.time, live_eta: status === "flying" ? iso(Date.parse(option.eta.time) + 30_000) : null, result: null, ...over };
}

const MIDPOINT = (a: string, b: string): [number, number] => [(coord.get(a)![0] + coord.get(b)![0]) / 2, (coord.get(a)![1] + coord.get(b)![1]) / 2];

export function aircraftAt(lon: number, lat: number, status: LiveAircraft["status"] = "idle", id = AIRCRAFT_ID, callsign = CALLSIGN): LiveAircraft {
  return { id, callsign, kind: "demo", lat, lon, alt_m: status === "flying" ? 300 : 20, heading_deg: 60, ground_speed_mps: status === "flying" ? 55 : 0, status, last_seen: iso(T0) };
}

export interface PilotOptions {
  /** Start already paired with `GOOD_CODE`'s session. */
  paired?: boolean;
  ackVersion?: string | null;
  kind?: "demo" | "unit";
  /** Let `/basemap/*` through to the preview server (nicer screenshots). */
  basemap?: boolean;
}

type Json = Record<string, unknown> | unknown[];

export class PilotMock {
  paired: boolean;
  ackVersion: string | null;
  kind: "demo" | "unit";
  disclaimer: Disclaimer = structuredClone(DISCLAIMER);
  aircraft: LiveAircraft = aircraftAt(...coord.get("ev-lal")!);
  flight: Flight | null = null;
  /** What `POST /api/routes` answers: options, or an error status with a body. */
  routeOptions: () => RouteOption[] = twoOptions;
  routeOver: Partial<RouteResponse> = {};
  routeFail: { status: number; body: Json | null } | null = null;
  flightFail: { status: number; body: Json } | null = null;
  endFail: { status: number; body: Json } | null = null;
  /** The offer the snapshots carry (null: none). Accepting it clears it; declining leaves it (the screen must not show it again). */
  offer: RerouteOffer | null = null;
  /** Answer `POST /api/flights/{id}/reroute` with this error instead of working. */
  rerouteFail: { status: number; body: Json } | null = null;
  /** Milliseconds the reroute call waits before it answers (to see the busy state). */
  rerouteDelay = 0;
  reroutePosts: { flight_id: string; body: any }[] = [];
  /** When set, the next call to any pilot API answers 401 (the session ended mid-use). */
  expire = false;
  /** Milliseconds `POST /api/pair` waits before it answers (to see the "Connecting" state). */
  pairDelay = 0;
  /** Leave the flight out of the snapshots (the client must then ask `GET /api/flights/{id}`). */
  hideFlight = false;
  pairPosts: unknown[] = [];
  ackPosts: unknown[] = [];
  routePosts: any[] = [];
  flightPosts: any[] = [];
  endPosts: string[] = [];
  logoutPosts = 0;
  sockets: WebSocketRoute[] = [];
  /** Every route response by request id: the Favorites tiles ask for routes too, so "the last one" is not the one being flown. */
  private responses = new Map<string, RouteResponse>();

  private opts: PilotOptions;

  constructor(opts: PilotOptions = {}) {
    this.opts = opts;
    this.paired = opts.paired ?? false;
    this.ackVersion = opts.ackVersion ?? null;
    this.kind = opts.kind ?? "demo";
    this.aircraft = { ...this.aircraft, kind: this.kind };
  }

  me(): PilotMe {
    return { aircraft_id: AIRCRAFT_ID, callsign: CALLSIGN, kind: this.kind, expires_at: iso(T0 + 12 * 3600_000), disclaimer_ack_version: this.ackVersion, aircraft: this.aircraft, flight: this.flight };
  }

  /** `GET /api/traffic`: a predicted level per corridor (cycling light, moderate, heavy), the same in every horizon. */
  traffic() {
    const levels: TrafficLevel[] = ["low", "low", "moderate", "heavy"];
    const edges = NETWORK.features
      .filter((f: any) => f.geometry.type === "LineString" && f.properties.kind === "corridor")
      .map((f: any, i: number) => ({ edge: `${f.properties.from}->${f.properties.to}`, now: levels[i % 4]!, in_15_min: levels[(i + 1) % 4]!, in_30_min: levels[(i + 2) % 4]! }));
    return { schema_version: "5.0", forecast_time: iso(T0), edges };
  }

  snapshot(): PilotSnapshot {
    const f = this.flight;
    return { schema_version: "5.0", server_time: iso(T0), aircraft: this.aircraft, flight: this.hideFlight ? null : f, nearby: [aircraftAt(...MIDPOINT("wp-lakeland", "wp-bartow"), "flying", "sim-p03", "SIMP03")], route_congestion: f && f.status !== "landed" ? f.option.segments : [], reroute_offer: this.offer };
  }

  push(): void {
    const msg = JSON.stringify({ type: "snapshot", payload: this.snapshot() });
    for (const ws of this.sockets) ws.send(msg);
  }

  /** Close every socket the way the server does when a session ends. */
  endSession(code = 4401): void {
    this.paired = false;
    const all = this.sockets;
    this.sockets = [];
    for (const ws of all) ws.close({ code, reason: "session ended" });
  }

  async install(page: Page): Promise<void> {
    await page.route(/\/basemap\//, (r) => (this.opts.basemap ? r.continue() : r.fulfill({ status: 404, body: "not found" })));
    await page.route(/\/readyz$/, (r) => json(r, 200, { status: "ok", forecaster: "aerolink-gbm", degraded: false }));
    await page.route(/\/api\//, (r) => void this.handle(r));
    await page.routeWebSocket(/\/ws\/pilot$/, (ws) => {
      if (!this.paired) {
        ws.close({ code: 4401, reason: "unauthorized" });
        return;
      }
      this.sockets.push(ws);
      ws.send(JSON.stringify({ type: "snapshot", payload: this.snapshot() }));
    });
  }

  private async handle(route: Route): Promise<void> {
    const req = route.request();
    const path = new URL(req.url()).pathname;
    const method = req.method();
    const body = (): any => {
      try {
        return req.postDataJSON() ?? {};
      } catch {
        return {};
      }
    };
    const apiErr = (status: number, error: string, message: string) => json(route, status, { detail: { error, message } });

    if (path === "/api/disclaimer") return json(route, 200, this.disclaimer);
    if (path === "/api/pair" && method === "POST") {
      const b = body();
      this.pairPosts.push(b);
      if (this.pairDelay) await new Promise((r) => setTimeout(r, this.pairDelay));
      const code = String(b.code ?? "").replace(/[\s-]/g, "").toUpperCase();
      if (code === LIMITED_CODE) return apiErr(429, "too_many_attempts", "too many wrong codes");
      if (b.aircraft_id !== AIRCRAFT_ID || code !== GOOD_CODE) return apiErr(401, "invalid_code", "invalid aircraft or code");
      this.paired = true;
      this.ackVersion = null;
      return json(route, 200, { aircraft_id: AIRCRAFT_ID, callsign: CALLSIGN, expires_at: iso(T0 + 12 * 3600_000) });
    }
    if (path.startsWith("/api/pilot/") || path === "/api/network" || path === "/api/traffic" || path === "/api/routes" || path.startsWith("/api/flights")) {
      if (!this.paired || this.expire) return apiErr(401, "session_required", "pair this screen first");
    }
    if (path === "/api/pilot/me") return json(route, 200, this.me());
    if (path === "/api/pilot/logout") {
      this.logoutPosts += 1;
      this.paired = false;
      return json(route, 200, { ok: true });
    }
    if (path === "/api/pilot/ack" && method === "POST") {
      const b = body();
      this.ackPosts.push(b);
      this.ackVersion = b.version ?? null;
      return route.fulfill({ status: 204 });
    }
    if (path === "/api/network") return json(route, 200, NETWORK);
    if (path === "/api/traffic") return json(route, 200, this.traffic());
    if (path === "/api/routes" && method === "POST") {
      const b = body();
      this.routePosts.push(b);
      if (this.routeFail) return this.routeFail.body ? json(route, this.routeFail.status, this.routeFail.body) : route.abort("failed");
      const resp = routeResponse(b, this.routeOptions(), this.routeOver);
      this.responses.set(resp.request_id, resp);
      return json(route, 200, resp);
    }
    if (path === "/api/flights" && method === "POST") {
      const b = body();
      this.flightPosts.push(b);
      if (this.flightFail) return json(route, this.flightFail.status, this.flightFail.body);
      const option = this.responses.get(b.request_id)?.options.find((o) => o.option_id === b.option_id);
      if (!option) return apiErr(404, "unknown_route", "that option was not offered for this request");
      this.flight = flightOf(option, "flying");
      this.aircraft = { ...this.aircraft, status: "flying" };
      return json(route, 201, this.flight);
    }
    const end = /^\/api\/flights\/([^/]+)\/end$/.exec(path);
    if (end && method === "POST") {
      this.endPosts.push(end[1]!);
      if (this.endFail) return json(route, this.endFail.status, this.endFail.body);
      const ended = { ...(this.flight ?? flightOf(twoOptions()[0]!, "flying")), status: "ended" as const, live_eta: null };
      this.flight = null;
      this.aircraft = { ...this.aircraft, status: "idle", ...(this.kind === "demo" ? { lon: coord.get("ev-lal")![0], lat: coord.get("ev-lal")![1] } : {}) };
      return json(route, 200, ended);
    }
    const rr = /^\/api\/flights\/([^/]+)\/reroute$/.exec(path);
    if (rr && method === "POST") {
      const b = body();
      this.reroutePosts.push({ flight_id: rr[1]!, body: b });
      if (this.rerouteDelay) await new Promise((r) => setTimeout(r, this.rerouteDelay));
      if (this.rerouteFail) return json(route, this.rerouteFail.status, this.rerouteFail.body);
      if (!this.flight || this.flight.status !== "flying") return apiErr(409, "not_flying", "the flight is not flying");
      if (!this.offer || this.offer.offer_id !== b.offer_id) return apiErr(409, "offer_expired", "that offer is no longer open");
      if (b.decision === "accept") {
        const o = this.offer;
        this.flight = { ...this.flight, option: { ...this.flight.option, path: o.path, waypoints: o.waypoints, segments: segmentsFor(o.path, ["low"]) } };
        this.offer = null;
      }
      return json(route, 200, this.flight);
    }
    const one = /^\/api\/flights\/([^/]+)$/.exec(path);
    if (one && method === "GET") return this.flight ? json(route, 200, this.flight) : apiErr(404, "unknown_flight", "no such flight");
    return apiErr(404, "mock_no_handler", `mock: no handler for ${method} ${path}`);
  }

  /** The flight lands: the aircraft sits at the destination and the result arrives. */
  land(faster: boolean, kind: ResultCase = "ai-vs-shortest"): void {
    if (!this.flight) throw new Error("no flight to land");
    const dest = this.flight.option.path.at(-1)!;
    this.flight = { ...this.flight, status: "landed", live_eta: null, result: resultFor(faster, kind) };
    this.aircraft = { ...this.aircraft, status: "idle", lon: coord.get(dest)![0], lat: coord.get(dest)![1] };
    this.push();
  }
}

function json(route: Route, status: number, body: unknown) {
  return route.fulfill({ status, contentType: "application/json", body: JSON.stringify(body) });
}

export async function setupPilot(page: Page, opts: PilotOptions = {}): Promise<PilotMock> {
  const m = new PilotMock(opts);
  await m.install(page);
  return m;
}

export { DISCLAIMER_VERSION };
