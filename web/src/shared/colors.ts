/** Traffic and aircraft colours (ported from the old `shared/colors.ts`; the vehicle and no-go colours are gone). */
import type { AircraftStatus, TrafficLevel } from "../api/types.ts";

export const TRAFFIC_COLOR: Record<TrafficLevel, string> = { low: "#34a853", moderate: "#f9ab00", heavy: "#d93025" };
export const TRAFFIC_LABEL: Record<TrafficLevel, string> = { low: "Light", moderate: "Moderate", heavy: "Heavy" };
/** Corridors with no traffic data yet. */
export const NO_DATA_COLOR = "#9aa7b5";

/** One colour per route option (rank 1..3), distinct from the traffic colours' meaning. */
export const ROUTE_COLORS = ["#1a73e8", "#8430ce", "#e8710a"];

export const AIRCRAFT_COLOR: Record<AircraftStatus, string> = { flying: "#1a73e8", paired: "#8430ce", idle: "#5f6c7b", parked: "#8a939c" };
export const LEVEL_RANK: Record<TrafficLevel, number> = { low: 0, moderate: 1, heavy: 2 };
