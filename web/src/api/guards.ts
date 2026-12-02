/**
 * Runtime guards for the v5 contracts. They mirror `contracts/schemas/*.json` closely enough that every valid example
 * passes and every invalid example fails (`guards.test.ts`). Objects are strict (unknown fields are errors), like the
 * schemas' `additionalProperties: false`.
 *
 * `problems(x)` functions return a list of human-readable problems (empty = valid). The app itself only uses the
 * light `looksLike*` checks on incoming messages, so a harmless backend addition never blanks a screen.
 */
import type { EvalBody, Flight, LiveSnapshot, PilotSnapshot, RerouteDecision, RouteRequest, RouteResponse, RouteSelection, Telemetry, Traffic } from "./types.ts";

type Check = (x: unknown, path: string) => string[];

const isObj = (x: unknown): x is Record<string, unknown> => typeof x === "object" && x !== null && !Array.isArray(x);

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const TIMESTAMP = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?(Z|[+-]\d{2}:\d{2})$/;

const str =
  (re?: RegExp, min = 0, max = Infinity): Check =>
  (x, p) => {
    if (typeof x !== "string") return [`${p}: expected a string`];
    if (x.length < min || x.length > max) return [`${p}: length out of range`];
    return re && !re.test(x) ? [`${p}: does not match ${re}`] : [];
  };
const num =
  (min = -Infinity, max = Infinity, exclusiveMax = false): Check =>
  (x, p) =>
    typeof x !== "number" || !Number.isFinite(x)
      ? [`${p}: expected a number`]
      : x < min || (exclusiveMax ? x >= max : x > max)
        ? [`${p}: ${x} out of range`]
        : [];
const bool: Check = (x, p) => (typeof x === "boolean" ? [] : [`${p}: expected a boolean`]);
const lit =
  (...values: unknown[]): Check =>
  (x, p) =>
    values.includes(x) ? [] : [`${p}: expected one of ${values.map((v) => JSON.stringify(v)).join(", ")}`];
const nullable =
  (c: Check): Check =>
  (x, p) =>
    x === null ? [] : c(x, p);
const arr =
  (item: Check, min = 0, max = Infinity): Check =>
  (x, p) => {
    if (!Array.isArray(x)) return [`${p}: expected an array`];
    if (x.length < min || x.length > max) return [`${p}: ${x.length} items out of range`];
    return x.flatMap((v, i) => item(v, `${p}[${i}]`));
  };
const obj =
  (required: Record<string, Check>, optional: Record<string, Check> = {}): Check =>
  (x, p) => {
    if (!isObj(x)) return [`${p}: expected an object`];
    const out: string[] = [];
    for (const [k, c] of Object.entries(required)) {
      if (!(k in x)) out.push(`${p}.${k}: missing`);
      else out.push(...c(x[k], `${p}.${k}`));
    }
    for (const k of Object.keys(x)) {
      if (k in required) continue;
      if (k in optional) out.push(...optional[k]!(x[k], `${p}.${k}`));
      else out.push(`${p}.${k}: unknown field`);
    }
    return out;
  };

const schemaVersion = lit("5.0");
const uuid = str(UUID);
const timestamp = str(TIMESTAMP);
const aircraftId = str(/^[a-z0-9][a-z0-9-]{1,31}$/);
const callsign = str(/^[A-Z0-9-]{2,10}$/);
const lat = num(-90, 90);
const lon = num(-180, 180);
const altM = num(-100, 10000);
const heading = num(0, 360, true);
const nodeId = str(/^[a-z]{2}-[a-z0-9-]+$/);
const edgeId = str(/^[a-z]{2}-[a-z0-9-]+->[a-z]{2}-[a-z0-9-]+$/);
const level = lit("low", "moderate", "heavy");
const forecaster = lit("aerolink-gbm", "cv");
const method = lit("shortest", "aerolink");

const etaWindow = obj({ time: timestamp, p10: timestamp, p90: timestamp });
const cost = obj({ travel_time_s: num(0), congestion_penalty: num(0, 1), lambda: num(0), total: num(0) });
const segment = obj({ from: nodeId, to: nodeId, enter_at: timestamp, level, expected_aircraft: num(0) });
const waypoint: Check = (x, p) => (Array.isArray(x) && x.length === 3 ? [...lat(x[0], `${p}[0]`), ...lon(x[1], `${p}[1]`), ...altM(x[2], `${p}[2]`)] : [`${p}: expected [lat, lon, alt_m]`]);
const routeOption = obj({
  option_id: uuid,
  is_recommended: bool,
  is_shortest: bool,
  distance_m: num(0),
  path: arr(nodeId, 2),
  waypoints: arr(waypoint, 2),
  eta: etaWindow,
  cost,
  segments: arr(segment, 1),
  explanation: str(undefined, 1, 400),
});
const liveAircraft = obj({
  id: aircraftId,
  callsign,
  kind: lit("demo", "unit", "sim"),
  lat,
  lon,
  alt_m: altM,
  heading_deg: heading,
  ground_speed_mps: num(0, 150),
  status: lit("idle", "paired", "flying", "parked"),
  last_seen: timestamp,
});
const flightSummary = obj({
  id: uuid,
  aircraft_id: aircraftId,
  path: arr(nodeId, 2),
  origin: nodeId,
  destination: nodeId,
  predicted_eta: timestamp,
  predicted_p10: timestamp,
  predicted_p90: timestamp,
  live_eta: nullable(timestamp),
});
const flightResult = obj({
  chosen: obj({ is_recommended: bool, is_shortest: bool, predicted_arrival: timestamp, actual_arrival: timestamp, travel_time_s: num(0) }),
  alternative: nullable(obj({ role: lit("shortest", "recommended", "next_best", "original"), is_recommended: bool, is_shortest: bool, travel_time_s: num(0), simulated: lit(true) })),
  alternative_reason: nullable(str(undefined, 0, 200)),
  difference_s: nullable(num()),
});
const flight = obj({
  schema_version: schemaVersion,
  flight_id: uuid,
  aircraft_id: aircraftId,
  status: lit("planned", "flying", "landed", "ended"),
  option: routeOption,
  predicted_eta: timestamp,
  live_eta: nullable(timestamp),
  result: nullable(flightResult),
});
const traffic = obj({
  schema_version: schemaVersion,
  forecast_time: timestamp,
  edges: arr(obj({ edge: edgeId, now: level, in_15_min: level, in_30_min: level }), 0, 200),
});
const liveSnapshot = obj({
  schema_version: schemaVersion,
  server_time: timestamp,
  forecaster,
  degraded: bool,
  sim: obj({ scenario: str(undefined, 1), state: str(undefined, 1), sim_time_s: num(0) }),
  aircraft: arr(liveAircraft),
  flights: arr(flightSummary),
  traffic,
  flight_results: arr(flight),
});
const rerouteOffer = obj({
  offer_id: uuid,
  flight_id: uuid,
  switch_node: nodeId,
  path: arr(nodeId, 2),
  waypoints: arr(waypoint, 2),
  current_remaining_s: num(0),
  offered_remaining_s: num(0),
  saving_s: (x, p) => (typeof x === "number" && Number.isFinite(x) && x <= 0 ? [`${p}: ${x} must be greater than 0`] : num(0)(x, p)),
  reason: str(undefined, 1, 200),
  explanation: str(undefined, 1, 400),
});
const rerouteDecision = obj({ schema_version: schemaVersion, message_id: uuid, offer_id: uuid, decision: lit("accept", "decline") });
const pilotSnapshot = obj({
  schema_version: schemaVersion,
  server_time: timestamp,
  aircraft: liveAircraft,
  flight: nullable(flight),
  nearby: arr(liveAircraft, 0, 50),
  route_congestion: arr(segment),
  reroute_offer: nullable(rerouteOffer),
});
const routeRequest = obj({ schema_version: schemaVersion, message_id: uuid, request_id: uuid, aircraft_id: aircraftId, timestamp, destination_node: nodeId }, { traffic_horizon_min: nullable(lit(0, 15, 30)) });
const routeSelection = obj({ schema_version: schemaVersion, message_id: uuid, request_id: uuid, aircraft_id: aircraftId, option_id: uuid, timestamp });
const routeResponseBase = obj({
  schema_version: schemaVersion,
  message_id: uuid,
  request_id: uuid,
  aircraft_id: aircraftId,
  status: lit("ok", "no_route", "error"),
  method,
  forecast_time: timestamp,
  forecaster,
  degraded: bool,
  graph_version: str(undefined, 1),
  constraints_cycle: str(/^\d{4}-\d{2}-\d{2}$/),
  reason: nullable(str(undefined, 0, 200)),
  options: arr(routeOption, 0, 3),
});
const routeResponse: Check = (x, p) => {
  const out = routeResponseBase(x, p);
  if (!isObj(x)) return out;
  const n = Array.isArray(x.options) ? x.options.length : 0;
  if (x.status === "ok" && n < 1) out.push(`${p}.options: status ok needs at least one option`);
  if (x.status !== "ok") {
    if (n > 0) out.push(`${p}.options: must be empty unless status is ok`);
    if (typeof x.reason !== "string") out.push(`${p}.reason: required unless status is ok`);
  }
  return out;
};
const telemetryRecord = obj(
  { schema_version: schemaVersion, aircraft_id: aircraftId, timestamp, lat, lon, heading_deg: heading, ground_speed_mps: num(0, 150) },
  { alt_m: altM, vertical_speed_mps: num(-50, 50), fix: lit("none", "2d", "3d"), hdop: num(0) },
);
const telemetry: Check = (x, p) => (Array.isArray(x) ? arr(telemetryRecord, 1, 100)(x, p) : telemetryRecord(x, p));

export const problems = {
  liveSnapshot: (x: unknown) => liveSnapshot(x, "live-snapshot"),
  pilotSnapshot: (x: unknown) => pilotSnapshot(x, "pilot-snapshot"),
  rerouteDecision: (x: unknown) => rerouteDecision(x, "reroute-decision"),
  flight: (x: unknown) => flight(x, "flight"),
  traffic: (x: unknown) => traffic(x, "traffic"),
  routeRequest: (x: unknown) => routeRequest(x, "route-request"),
  routeResponse: (x: unknown) => routeResponse(x, "route-response"),
  routeSelection: (x: unknown) => routeSelection(x, "route-selection"),
  telemetry: (x: unknown) => telemetry(x, "telemetry"),
};

/**
 * `GET /api/eval` (= `backend/eval-results/eval.json`, schema `aerolink-eval/1`): checks the fields the Ops panel reads.
 * Not a frozen contract: the panel shows "no results" when this fails rather than guessing.
 */
export function problemsEval(x: unknown): string[] {
  const out: string[] = [];
  if (!isObj(x)) return ["eval: expected an object"];
  if (x.schema !== "aerolink-eval/1") out.push(`eval.schema: expected "aerolink-eval/1"`);
  if (typeof x.synthetic !== "boolean") out.push("eval.synthetic: expected a boolean");
  if (!isObj(x.summary)) out.push("eval.summary: missing");
  const d = x.demo;
  if (!isObj(d) || !("window_s" in d) || (d.window_s !== null && typeof d.window_s !== "number")) out.push("eval.demo.window_s: expected a number or null");
  if (!Array.isArray(x.scenarios)) return [...out, "eval.scenarios: expected an array"];
  x.scenarios.forEach((s, i) => {
    const c = isObj(s) && isObj(s.configs) ? s.configs : null;
    for (const k of ["B0", "AI"]) {
      const cfg = c?.[k];
      if (!isObj(cfg) || typeof cfg.trips !== "number" || !isObj(cfg.route_travel_time) || typeof cfg.route_travel_time.door_to_door_mean_s !== "number")
        out.push(`eval.scenarios[${i}].configs.${k}: missing trips or route_travel_time`);
    }
  });
  return out;
}
export const isEval = (x: unknown): x is EvalBody => problemsEval(x).length === 0;

/** Map of contract example folder name to its checker (used by the contract test). */
export const GUARDS_BY_MESSAGE: Record<string, (x: unknown) => string[]> = {
  "live-snapshot": problems.liveSnapshot,
  "pilot-snapshot": problems.pilotSnapshot,
  flight: problems.flight,
  traffic: problems.traffic,
  "route-request": problems.routeRequest,
  "route-response": problems.routeResponse,
  "route-selection": problems.routeSelection,
  "reroute-decision": problems.rerouteDecision,
  telemetry: problems.telemetry,
};

export const isLiveSnapshot = (x: unknown): x is LiveSnapshot => problems.liveSnapshot(x).length === 0;
export const isPilotSnapshot = (x: unknown): x is PilotSnapshot => problems.pilotSnapshot(x).length === 0;
export const isFlight = (x: unknown): x is Flight => problems.flight(x).length === 0;
export const isTraffic = (x: unknown): x is Traffic => problems.traffic(x).length === 0;
export const isRouteRequest = (x: unknown): x is RouteRequest => problems.routeRequest(x).length === 0;
export const isRouteResponse = (x: unknown): x is RouteResponse => problems.routeResponse(x).length === 0;
export const isRouteSelection = (x: unknown): x is RouteSelection => problems.routeSelection(x).length === 0;
export const isRerouteDecision = (x: unknown): x is RerouteDecision => problems.rerouteDecision(x).length === 0;
export const isTelemetry = (x: unknown): x is Telemetry | Telemetry[] => problems.telemetry(x).length === 0;

/** Light checks for the live socket: just enough to trust the fields the UI reads. */
export function looksLikeLiveSnapshot(x: unknown): x is LiveSnapshot {
  return isObj(x) && x.schema_version === "5.0" && Array.isArray(x.aircraft) && Array.isArray(x.flights) && isObj(x.traffic) && Array.isArray((x.traffic as Record<string, unknown>).edges) && isObj(x.sim) && Array.isArray(x.flight_results);
}
export function looksLikePilotSnapshot(x: unknown): x is PilotSnapshot {
  return isObj(x) && x.schema_version === "5.0" && isObj(x.aircraft) && Array.isArray(x.nearby) && Array.isArray(x.route_congestion);
}
