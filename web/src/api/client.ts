/**
 * Typed fetch wrappers for every endpoint in PLAN-Simplify 4.2. Nothing here throws: each call resolves to a
 * `Result`, so a failing backend never produces an unhandled promise rejection.
 *
 * Base URL: `VITE_API_BASE` (empty = same origin, which is how prod and the Vite proxy work).
 * Cookies (`aerolink_ops`, `aerolink_pilot`) are same-origin and set by the backend; this file never reads them.
 */
import { uuid } from "../pilot/helpers.ts";
import type {
  AircraftRow,
  Disclaimer,
  Flight,
  NetworkCollection,
  OpsMe,
  PairResponse,
  PilotMe,
  Readyz,
  RerouteDecision,
  RouteRequest,
  RouteResponse,
  RouteSelection,
  ScenarioList,
  Telemetry,
  Traffic,
} from "./types.ts";

export type Result<T> = { ok: true; status: number; data: T } | { ok: false; status: number; kind: "http" | "network" | "invalid"; error: string; /** the API's machine code (`detail.error`), when it sent one */ code?: string };

const BASE: string = (import.meta.env?.VITE_API_BASE as string | undefined) ?? "";

export function apiUrl(path: string): string {
  return `${BASE}${path}`;
}

function codeFrom(body: unknown): string | undefined {
  const d = body && typeof body === "object" ? (body as { detail?: unknown }).detail : undefined;
  const e = d && typeof d === "object" && !Array.isArray(d) ? (d as { error?: unknown }).error : undefined;
  return typeof e === "string" ? e : undefined;
}

/** Best human-readable message from an error body (`{detail: "..."}`, `{detail: {error, message}}` or `{detail: [{msg}]}`). */
function messageFrom(body: unknown, fallback: string): string {
  if (body && typeof body === "object" && "detail" in body) {
    const d = (body as { detail: unknown }).detail;
    if (typeof d === "string") return d;
    if (d && typeof d === "object" && !Array.isArray(d) && typeof (d as { message?: unknown }).message === "string") return (d as { message: string }).message;
    if (Array.isArray(d) && d.length && typeof d[0] === "object" && d[0] && "msg" in d[0]) return String((d[0] as { msg: unknown }).msg);
  }
  return fallback;
}

export async function request<T>(method: string, path: string, body?: unknown, init: { signal?: AbortSignal; headers?: Record<string, string> } = {}): Promise<Result<T>> {
  try {
    const res = await fetch(apiUrl(path), {
      method,
      credentials: "same-origin",
      headers: { Accept: "application/json", ...(body === undefined ? {} : { "Content-Type": "application/json" }), ...init.headers },
      body: body === undefined ? undefined : JSON.stringify(body),
      signal: init.signal,
    });
    const text = await res.text();
    let parsed: unknown = undefined;
    if (text) {
      try {
        parsed = JSON.parse(text);
      } catch {
        if (res.ok) return { ok: false, status: res.status, kind: "invalid", error: "The server sent a response that is not JSON." };
      }
    }
    if (!res.ok) return { ok: false, status: res.status, kind: "http", error: messageFrom(parsed, `Request failed (${res.status})`), code: codeFrom(parsed) };
    return { ok: true, status: res.status, data: parsed as T };
  } catch (e) {
    return { ok: false, status: 0, kind: "network", error: e instanceof Error ? e.message : "Network error" };
  }
}

const get = <T>(path: string) => request<T>("GET", path);
const post = <T>(path: string, body?: unknown) => request<T>("POST", path, body ?? {});

export const api = {
  // open
  healthz: () => get<unknown>("/healthz"),
  readyz: () => get<Readyz>("/readyz"),
  disclaimer: () => get<Disclaimer>("/api/disclaimer"),
  // Ops session
  login: (username: string, password: string) => post<OpsMe>("/api/auth/login", { username, password }),
  logout: () => post<unknown>("/api/auth/logout"),
  me: () => get<OpsMe>("/api/auth/me"),
  ack: (version: string) => post<OpsMe>("/api/auth/ack", { version }),
  // pairing and the pilot's paired screen (EPIC-07 builds the UI on these)
  pair: (aircraft_id: string, code: string) => post<PairResponse>("/api/pair", { aircraft_id, code }),
  pilotMe: () => get<PilotMe>("/api/pilot/me"),
  pilotLogout: () => post<unknown>("/api/pilot/logout"),
  pilotAck: (version: string) => post<unknown>("/api/pilot/ack", { version }),
  // airspace, state, planning
  network: () => get<NetworkCollection>("/api/network"),
  state: () => get<unknown>("/api/state"),
  traffic: () => get<Traffic>("/api/traffic"),
  routes: (req: RouteRequest) => post<RouteResponse>("/api/routes", req),
  createFlight: (sel: RouteSelection) => post<Flight>("/api/flights", sel),
  endFlight: (id: string) => post<Flight>(`/api/flights/${encodeURIComponent(id)}/end`),
  /** In-flight reroute: accept or decline the offer in the pilot snapshot. Accept answers with the flight on its new path. */
  reroute: (flightId: string, offerId: string, decision: "accept" | "decline") => {
    const body: RerouteDecision = { schema_version: "5.0", message_id: uuid(), offer_id: offerId, decision };
    return post<Flight>(`/api/flights/${encodeURIComponent(flightId)}/reroute`, body);
  },
  flight: (id: string) => get<Flight>(`/api/flights/${encodeURIComponent(id)}`),
  /** External units only (device token as bearer); the web app itself never posts telemetry. */
  telemetry: (records: Telemetry | Telemetry[], deviceToken: string) =>
    request<unknown>("POST", "/api/telemetry", records, { headers: { Authorization: `Bearer ${deviceToken}` } }),
  // Ops: aircraft and QR
  aircraft: () => get<AircraftRow[]>("/api/aircraft"),
  qrUrl: (id: string) => apiUrl(`/api/aircraft/${encodeURIComponent(id)}/qr`),
  rotateCode: (id: string) => post<unknown>(`/api/aircraft/${encodeURIComponent(id)}/rotate-code`),
  // Ops: scenarios
  scenarios: () => get<ScenarioList>("/api/scenarios"),
  setScenario: (name: string) => request<{ scenario: string; state: string }>("PUT", "/api/scenario", { name }),
};

export type Api = typeof api;
