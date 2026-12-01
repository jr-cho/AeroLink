/**
 * ASSUMED body shapes (W7). Every API body that no frozen v5 contract fixes is declared here, with the sample data the
 * mocks serve. When EPIC-04's final API table (and EPIC-08's `eval.json`) arrive, reconcile by editing THIS file only:
 * the app's `src/api/types.ts` re-exports these types, so a diff here shows exactly what changed.
 *
 * Nothing here may import from node: it is also type-imported by the app. No credentials anywhere.
 */
import type { Flight, Forecaster, LiveAircraft } from "../../src/api/types.ts";

// ---------------------------------------------------------------------------------------------------------------
// Types (ASSUMED unless a comment says the source)
// ---------------------------------------------------------------------------------------------------------------

/** `GET /api/disclaimer` (open). Source: PLAN-Simplify 4.2 and SPEC-04 Q11 `{version, banner, pilot, ops}`. */
export interface Disclaimer {
  version: string;
  banner: string;
  pilot: string;
  ops: string;
}

/** `GET /readyz` (open). Source: SPEC-04 ("forecaster in use, degraded, model version, sim scenario/state, ops_users_configured"); exact keys ASSUMED. */
export interface Readyz {
  status: string;
  forecaster: Forecaster;
  degraded: boolean;
  model_version?: string;
  sim?: { scenario: string; state: string };
  ops_users_configured?: string[];
  /** demo flights that raised or timed out since start (backend `/readyz`) */
  demo_flight_failures?: number;
}

/** `POST /api/auth/login` (200) and `GET /api/auth/me` (200). `disclaimer_ack_version`: SPEC-06 W1. Other keys ASSUMED. */
export interface OpsMe {
  username: "Admin" | "Judge" | string;
  /** Display name (EPIC-04 final table). */
  name: string;
  /** When the session cookie ends (EPIC-04 final table). */
  expires_at: string;
  /** The disclaimer version this session has acknowledged, or null when it has not acknowledged one yet. */
  disclaimer_ack_version: string | null;
}

/** `GET /api/pilot/me` (200). Source: EPIC-04 API table (reconciled by EPIC-07; was `{aircraft, disclaimer_ack_version}`). */
export interface PilotMe {
  aircraft_id: string;
  callsign: string;
  kind: "demo" | "unit";
  expires_at: string;
  /** The disclaimer version this paired screen session has acknowledged, or null. */
  disclaimer_ack_version: string | null;
  aircraft: LiveAircraft | null;
  flight: Flight | null;
}

/** `POST /api/pair` (200). Source: EPIC-04 API table. Errors: 401 `invalid_code`, 429 `too_many_attempts`. */
export interface PairResponse {
  aircraft_id: string;
  callsign: string;
  expires_at: string;
}

/** One row of `GET /api/aircraft` (ops). Source for id/callsign/kind/status: PLAN-Simplify 4.2; `paired_screens`: SPEC-04;
 *  `pairing_url` and `last_seen` per EPIC-04's final table (both nullable); `last_telemetry` is also sent and ignored. */
export interface AircraftRow {
  id: string;
  callsign: string;
  kind: "demo" | "unit";
  status: "idle" | "paired" | "flying";
  paired_screens: number;
  last_seen: string | null;
  /** null when the code exists only as a hash (units, always): the QR then answers 409 `code_not_recoverable`. */
  pairing_url: string | null;
}

/** `GET /api/scenarios` ASSUMED. `PUT /api/scenario` takes `{name}` and answers `{scenario, state}` (ASSUMED). */
export interface ScenarioList {
  current: string;
  state: string;
  scenarios: { name: string; description: string }[];
}

/** `GET /api/predictions/accuracy` ASSUMED: live prediction vs actual over the recent landed flights. */
export interface AccuracyBody {
  forecaster: Forecaster;
  n_flights: number;
  eta_mae_s: number | null;
  eta_p90_abs_error_s: number | null;
  /** share of landed flights whose actual arrival fell inside the predicted p10..p90 window, 0..1 */
  coverage: number | null;
  samples: { flight_id: string; callsign: string; predicted_arrival: string; actual_arrival: string; error_s: number }[];
}

/** One config (B0 or AI) of one scenario in `GET /api/eval` (= `backend/eval-results/eval.json`). B0 has no ETA and no recommendations (null). */
export interface EvalConfig {
  trips: number;
  route_travel_time: { door_to_door_mean_s: number; door_to_door_p95_s: number; trip_mean_s: number; trip_p95_s: number };
  eta: { mae_s: number; p90_s: number; coverage_p10_p90: number; flights: number } | null;
  recommendation_frequency: { requests: number; differs_from_shortest: number; share: number } | null;
  congestion_detection: {
    bin_s: number;
    horizon_s: number;
    precision: number | null;
    recall: number | null;
    predicted_heavy: number;
    actual_heavy: number;
    true_positive: number;
  };
  prediction_error: { count_mae: number; bins: number };
}

export interface EvalScenario {
  scenario: string;
  seed: number;
  duration_s: number;
  synthetic_slowdown: boolean;
  repeatable: boolean;
  configs: { B0: EvalConfig; AI: EvalConfig };
  delta_ai_minus_b0: { door_to_door_mean_s: number; door_to_door_p95_s: number };
  note: string;
}

export interface EvalControl {
  departures_where_ai_differs: number;
  samples: number;
  window_s: number | null;
}

/** `GET /api/eval`: exactly `backend/eval-results/eval.json` (schema `aerolink-eval/1`, written by `python -m aerolink.eval.harness`). */
export interface EvalBody {
  schema: string;
  generated_by: string;
  network: string;
  ai_forecaster: Forecaster;
  lambda_s: number;
  /** every scenario is simulated traffic */
  synthetic: boolean;
  scenarios: EvalScenario[];
  summary: { scenarios: number; ai_better: number; equal: number; ai_worse: number; tolerance_s: number; p95_tolerance: number };
  controls: Record<string, Record<string, EvalControl>>;
  /** `window_s` null = no departure window where the AI's route beats shortest path (NO-WIN); `reason` says why. */
  demo: { origin: string; destination: string; window_s: number | null; window_resolution_s: number; reason?: string };
}

export interface NetworkProps {
  id?: string;
  kind: "node" | "corridor" | "connector";
  name?: string;
  from?: string;
  to?: string;
  highway?: string;
  /** true on the 6 eVTOL sites the aircraft fly to (EPIC-03 interface facts); the 22 helipads are not drawn. */
  destination?: boolean;
}
/** `GET /api/network` ASSUMED: the committed `airspace/central-fl-v1.geojson` features plus `destination` on nodes. */
export type NetworkCollection = GeoJSON.FeatureCollection<GeoJSON.Point | GeoJSON.LineString, NetworkProps>;

// ---------------------------------------------------------------------------------------------------------------
// Sample data served by the mocks
// ---------------------------------------------------------------------------------------------------------------

export const BANNER = "Prototype · advisory only · not certified · not for flight · not ATC";
export const DISCLAIMER_VERSION = "2026-11-30";

/** SPEC-04 Q11, verbatim. */
export const DISCLAIMER: Disclaimer = {
  version: DISCLAIMER_VERSION,
  banner: BANNER,
  pilot:
    "AeroLink is a prototype and is advisory only. It is not certified or approved by the FAA, and it is not an air " +
    "traffic control service or a collision-avoidance system. Its AI predicts traffic and suggests routes, and it can " +
    "be wrong or out of date. Traffic shown is simulated or reported by AeroLink units only and can be incomplete or " +
    "delayed, so an empty screen does not mean the sky is empty. You, as pilot in command, remain responsible for the " +
    "safe operation of your aircraft: keep looking outside and follow the clearances and instructions ATC gives you " +
    "directly. A route recommendation in AeroLink is not a clearance. AeroLink records your aircraft's position and " +
    "routes and shows them to AeroLink Ops staff.",
  ops:
    "AeroLink is a prototype and is advisory only. It is not an FAA system, and nothing here replaces your approved " +
    "displays, procedures or authority. Its AI predicts traffic and may be wrong or out of date. Traffic shown is " +
    "simulated or reported by AeroLink units only and can be incomplete or delayed. Nothing AeroLink shows is an ATC " +
    "clearance or instruction; use your normal channels. AeroLink records your actions under your username.",
};

export const READYZ_OK: Readyz = {
  status: "ok",
  forecaster: "aerolink-gbm",
  degraded: false,
  model_version: "aerolink-gbm",
  sim: { scenario: "demo_congestion", state: "running" },
  ops_users_configured: ["Admin", "Judge"],
};
export const READYZ_DEGRADED: Readyz = { ...READYZ_OK, forecaster: "cv", degraded: true, model_version: "cv" };

export const SCENARIOS: ScenarioList = {
  current: "demo_congestion",
  state: "running",
  scenarios: [
    { name: "demo_congestion", description: "Congestion builds on the Auburndale corridor" },
    { name: "nominal_day", description: "A normal day of traffic" },
    { name: "i4_peak", description: "I-4 corridor at the evening peak" },
  ],
};

export function aircraftRows(site = "https://aerolink.example"): AircraftRow[] {
  const row = (id: string, callsign: string, kind: "demo" | "unit", status: AircraftRow["status"], paired: number): AircraftRow => ({
    id,
    callsign,
    kind,
    status,
    paired_screens: paired,
    last_seen: "2026-11-24T12:30:10Z",
    pairing_url: `${site}/device/${id}?code=MOCKCODE${id.slice(-2).toUpperCase()}00`,
  });
  const unit = { ...row("unit-001", "UNIT1", "unit", "idle", 0), pairing_url: null, last_seen: null };
  return [row("demo-01", "DEMO1", "demo", "flying", 1), row("demo-02", "DEMO2", "demo", "idle", 0), row("demo-03", "DEMO3", "demo", "paired", 1), unit];
}

export const ACCURACY: AccuracyBody = {
  forecaster: "aerolink-gbm",
  n_flights: 3,
  eta_mae_s: 41,
  eta_p90_abs_error_s: 88,
  coverage: 0.67,
  samples: [
    { flight_id: "c0ffee00-1234-4abc-8def-0123456789ab", callsign: "DEMO1", predicted_arrival: "2026-11-24T12:49:10Z", actual_arrival: "2026-11-24T12:49:40Z", error_s: 30 },
  ],
};
