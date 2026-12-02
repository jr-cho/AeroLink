/**
 * TypeScript types for the frozen v5 contracts (`contracts/schemas/*.schema.json`), written by hand.
 * `guards.ts` checks examples against them at runtime, and `guards.test.ts` runs every valid and invalid example in
 * `contracts/examples/`, so a contract change that is not mirrored here fails a test.
 *
 * Bodies that no contract fixes (aircraft list, accuracy, eval, scenarios, ...) are NOT here: their assumed shapes
 * live in `web/tests/mock/shapes.ts` and are re-exported below until the real API table replaces them.
 */

export const SCHEMA_VERSION = "5.0" as const;

export type TrafficLevel = "low" | "moderate" | "heavy";
export type Forecaster = "aerolink-gbm" | "cv";
export type RouteMethod = "shortest" | "aerolink";
export type AircraftKind = "demo" | "unit" | "sim";
export type AircraftStatus = "idle" | "paired" | "flying" | "parked";
export type FlightStatus = "planned" | "flying" | "landed" | "ended";

export interface EtaWindow {
  time: string;
  p10: string;
  p90: string;
}

/** C = T + lambda * P. `congestion_penalty` is P in [0, 1]. */
export interface Cost {
  travel_time_s: number;
  congestion_penalty: number;
  lambda: number;
  total: number;
}

export interface SegmentCongestion {
  from: string;
  to: string;
  enter_at: string;
  level: TrafficLevel;
  expected_aircraft: number;
}

export interface RouteOption {
  option_id: string;
  is_recommended: boolean;
  is_shortest: boolean;
  distance_m: number;
  path: string[];
  /** [lat, lon, alt_m] */
  waypoints: [number, number, number][];
  eta: EtaWindow;
  cost: Cost;
  segments: SegmentCongestion[];
  explanation: string;
}

export interface LiveAircraft {
  id: string;
  callsign: string;
  kind: AircraftKind;
  lat: number;
  lon: number;
  alt_m: number;
  heading_deg: number;
  ground_speed_mps: number;
  status: AircraftStatus;
  last_seen: string;
}

export interface FlightSummary {
  id: string;
  aircraft_id: string;
  path: string[];
  /** first and last node of `path` */
  origin: string;
  destination: string;
  predicted_eta: string;
  /** the AI's likely range for the arrival (the selected option's eta.p10 / eta.p90) */
  predicted_p10: string;
  predicted_p90: string;
  /** the current AI estimate from the live position (what the pilot sees as flight.live_eta); null when not computable */
  live_eta: string | null;
}

/** Why the simulated alternative was flown: the shortest path, the recommended option, or the best other option; `original` is the route the pilot was flying before accepting an in-flight reroute. */
export type AlternativeRole = "shortest" | "recommended" | "next_best" | "original";

export interface FlightResult {
  chosen: { is_recommended: boolean; is_shortest: boolean; predicted_arrival: string; actual_arrival: string; travel_time_s: number };
  /** null when there was no other option that could be flown (then `alternative_reason` says why) */
  alternative: { role: AlternativeRole; is_recommended: boolean; is_shortest: boolean; travel_time_s: number; simulated: true } | null;
  alternative_reason: string | null;
  /** alternative.travel_time_s - chosen.travel_time_s (positive: the chosen route was faster); null without an alternative */
  difference_s: number | null;
}

export interface Flight {
  schema_version: "5.0";
  flight_id: string;
  aircraft_id: string;
  status: FlightStatus;
  option: RouteOption;
  predicted_eta: string;
  live_eta: string | null;
  result: FlightResult | null;
}

export interface TrafficEdge {
  /** "<from-node>-><to-node>" */
  edge: string;
  now: TrafficLevel;
  in_15_min: TrafficLevel;
  in_30_min: TrafficLevel;
}

export interface Traffic {
  schema_version: "5.0";
  forecast_time: string;
  edges: TrafficEdge[];
}

export interface LiveSnapshot {
  schema_version: "5.0";
  server_time: string;
  forecaster: Forecaster;
  degraded: boolean;
  sim: { scenario: string; state: string; sim_time_s: number };
  aircraft: LiveAircraft[];
  flights: FlightSummary[];
  traffic: Traffic;
  flight_results: Flight[];
}

/** In flight: a faster way to the same destination. Advisory: the pilot accepts or declines. */
export interface RerouteOffer {
  offer_id: string;
  flight_id: string;
  switch_node: string;
  path: string[];
  /** [lat, lon, alt_m] */
  waypoints: [number, number, number][];
  current_remaining_s: number;
  offered_remaining_s: number;
  /** current_remaining_s - offered_remaining_s, always > 0 */
  saving_s: number;
  reason: string;
  explanation: string;
}

export interface RerouteDecision {
  schema_version: "5.0";
  message_id: string;
  offer_id: string;
  decision: "accept" | "decline";
}

export interface PilotSnapshot {
  schema_version: "5.0";
  server_time: string;
  aircraft: LiveAircraft;
  flight: Flight | null;
  nearby: LiveAircraft[];
  route_congestion: SegmentCongestion[];
  reroute_offer: RerouteOffer | null;
}

export interface RouteRequest {
  schema_version: "5.0";
  message_id: string;
  request_id: string;
  aircraft_id: string;
  timestamp: string;
  destination_node: string;
  /** How far ahead traffic is read for the options (minutes; 0 = as it is now). Absent or null reads the whole forecast. */
  traffic_horizon_min?: 0 | 15 | 30 | null;
}

export interface RouteResponse {
  schema_version: "5.0";
  message_id: string;
  request_id: string;
  aircraft_id: string;
  status: "ok" | "no_route" | "error";
  method: RouteMethod;
  forecast_time: string;
  forecaster: Forecaster;
  degraded: boolean;
  graph_version: string;
  constraints_cycle: string;
  reason: string | null;
  options: RouteOption[];
}

export interface RouteSelection {
  schema_version: "5.0";
  message_id: string;
  request_id: string;
  aircraft_id: string;
  option_id: string;
  timestamp: string;
}

export interface Telemetry {
  schema_version: "5.0";
  aircraft_id: string;
  timestamp: string;
  lat: number;
  lon: number;
  alt_m?: number;
  heading_deg: number;
  ground_speed_mps: number;
  vertical_speed_mps?: number;
  fix?: "none" | "2d" | "3d";
  hdop?: number;
}

export type {
  AccuracyBody,
  AircraftRow,
  Disclaimer,
  EvalBody,
  EvalConfig,
  EvalScenario,
  NetworkCollection,
  OpsMe,
  PairResponse,
  PilotMe,
  Readyz,
  ScenarioList,
} from "../../tests/mock/shapes.ts";
