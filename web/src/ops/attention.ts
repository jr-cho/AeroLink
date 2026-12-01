/** Pure rules behind the Operations tab: what needs attention, the congestion hotspots and the flights board rows. */
import type { FlightSummary, LiveAircraft, LiveSnapshot, NetworkCollection, TrafficLevel } from "../api/types.ts";
import { edgeKey } from "../map/network.ts";
import { LEVEL_RANK } from "../shared/colors.ts";

export const NO_SIGNAL_S = 30;
export type Horizon = "now" | "in_15_min" | "in_30_min";
export const HORIZON_KEYS: Horizon[] = ["now", "in_15_min", "in_30_min"];
type Names = ReadonlyMap<string, string>;
type Coords = ReadonlyMap<string, [number, number]>;

export interface AttentionItem {
  key: string;
  kind: "late" | "no_signal" | "congestion" | "demo_failures";
  text: string;
  /** the aircraft a click selects on the map; null for items that are not about one aircraft */
  aircraftId: string | null;
}

const ms = (t: string) => new Date(t).getTime();
const name = (id: string, names: Names) => names.get(id) ?? id;
const callsignOf = (snapshot: LiveSnapshot, id: string) => snapshot.aircraft.find((a) => a.id === id)?.callsign ?? id;

/** Node id to [lon, lat], from `GET /api/network`. */
export function nodeCoords(net: NetworkCollection | null): Map<string, [number, number]> {
  const m = new Map<string, [number, number]>();
  for (const f of net?.features ?? []) {
    if (f.geometry.type === "Point" && f.properties.id) m.set(f.properties.id, f.geometry.coordinates as [number, number]);
  }
  return m;
}

/** Squared distance (in degrees, longitude scaled by cos(lat)) from a point to a segment. */
function segDist2(p: [number, number], a: [number, number], b: [number, number]): number {
  const k = Math.cos((p[1] * Math.PI) / 180);
  const px = p[0] * k, ax = a[0] * k, bx = b[0] * k;
  const dx = bx - ax, dy = b[1] - a[1];
  const len2 = dx * dx + dy * dy;
  const t = len2 === 0 ? 0 : Math.max(0, Math.min(1, ((px - ax) * dx + (p[1] - a[1]) * dy) / len2));
  const x = ax + t * dx - px, y = a[1] + t * dy - p[1];
  return x * x + y * y;
}

/**
 * The corridors (as [from, to] pairs) a flight still has ahead. A flight that has not left (aircraft not flying) or whose
 * node positions are unknown still has its whole path ahead; a flying one has the path from the nearest segment on.
 */
export function remainingEdges(path: string[], aircraft: LiveAircraft | undefined, coords: Coords): [string, string][] {
  const edges: [string, string][] = [];
  for (let i = 0; i + 1 < path.length; i++) edges.push([path[i]!, path[i + 1]!]);
  if (!aircraft || aircraft.status !== "flying") return edges;
  const at: [number, number] = [aircraft.lon, aircraft.lat];
  let best = -1, bestD = Infinity;
  edges.forEach(([a, b], i) => {
    const ca = coords.get(a), cb = coords.get(b);
    if (!ca || !cb) return;
    const d = segDist2(at, ca, cb);
    if (d < bestD) {
      bestD = d;
      best = i;
    }
  });
  return best < 0 ? edges : edges.slice(best);
}

/** The traffic row of a corridor, either direction, merged to the worst level per horizon. */
function trafficByCorridor(snapshot: LiveSnapshot): Map<string, Record<Horizon, TrafficLevel>> {
  const m = new Map<string, Record<Horizon, TrafficLevel>>();
  for (const e of snapshot.traffic.edges) {
    const [a, b] = e.edge.split("->");
    if (!a || !b) continue;
    const k = edgeKey(a, b);
    const cur = m.get(k);
    const next = { now: e.now, in_15_min: e.in_15_min, in_30_min: e.in_30_min };
    if (!cur) m.set(k, next);
    else for (const h of HORIZON_KEYS) if (LEVEL_RANK[next[h]] > LEVEL_RANK[cur[h]]) cur[h] = next[h];
  }
  return m;
}

/** Minutes the live ETA runs past the AI-predicted arrival, when it is past the likely range (p90); else null. */
export function lateMinutes(f: FlightSummary): number | null {
  if (!f.live_eta || ms(f.live_eta) <= ms(f.predicted_p90)) return null;
  return Math.round((ms(f.live_eta) - ms(f.predicted_eta)) / 60_000);
}

export function attentionItems(snapshot: LiveSnapshot | null, names: Names, coords: Coords, demoFailures: number): AttentionItem[] {
  if (!snapshot) return [];
  const items: AttentionItem[] = [];
  const traffic = trafficByCorridor(snapshot);
  for (const f of snapshot.flights) {
    const cs = callsignOf(snapshot, f.aircraft_id);
    const late = lateMinutes(f);
    if (late !== null) items.push({ key: `late-${f.id}`, kind: "late", text: `${cs} running late: +${late} min`, aircraftId: f.aircraft_id });
  }
  for (const a of snapshot.aircraft) {
    const gap = Math.round((ms(snapshot.server_time) - ms(a.last_seen)) / 1000);
    if (gap > NO_SIGNAL_S) items.push({ key: `signal-${a.id}`, kind: "no_signal", text: `${a.callsign} no signal for ${gap} s`, aircraftId: a.id });
  }
  for (const f of snapshot.flights) {
    const cs = callsignOf(snapshot, f.aircraft_id);
    const ac = snapshot.aircraft.find((a) => a.id === f.aircraft_id);
    for (const [a, b] of remainingEdges(f.path, ac, coords)) {
      const row = traffic.get(edgeKey(a, b));
      const when = row?.in_15_min === "heavy" ? 15 : row?.in_30_min === "heavy" ? 30 : 0;
      if (when) {
        items.push({ key: `cong-${f.id}-${a}-${b}`, kind: "congestion", text: `${cs}: heavy traffic predicted on ${name(a, names)} to ${name(b, names)} in ${when} min`, aircraftId: f.aircraft_id });
      }
    }
  }
  if (demoFailures > 0) {
    items.push({ key: "demo-failures", kind: "demo_failures", text: `${demoFailures} demo ${demoFailures === 1 ? "flight" : "flights"} failed to simulate`, aircraftId: null });
  }
  return items;
}

export interface Hotspot {
  edge: string;
  from: string;
  to: string;
  level: TrafficLevel;
  flights: number;
}

/** Per horizon: the heavy corridors, or the moderate ones when none is heavy, each with the active flights whose path uses it. */
export function hotspots(snapshot: LiveSnapshot | null): Record<Horizon, Hotspot[]> {
  const out: Record<Horizon, Hotspot[]> = { now: [], in_15_min: [], in_30_min: [] };
  if (!snapshot) return out;
  const use = new Map<string, number>();
  for (const f of snapshot.flights) {
    const seen = new Set<string>();
    for (let i = 0; i + 1 < f.path.length; i++) seen.add(edgeKey(f.path[i]!, f.path[i + 1]!));
    for (const k of seen) use.set(k, (use.get(k) ?? 0) + 1);
  }
  const corridors = new Map<string, { from: string; to: string; row: Record<Horizon, TrafficLevel> }>();
  for (const [k, row] of trafficByCorridor(snapshot)) {
    const edge = snapshot.traffic.edges.find((e) => { const [a, b] = e.edge.split("->"); return a && b && edgeKey(a, b) === k; })!;
    const [from, to] = edge.edge.split("->");
    corridors.set(k, { from: from!, to: to!, row });
  }
  for (const h of HORIZON_KEYS) {
    const all = [...corridors.entries()].map(([k, c]) => ({ edge: k, from: c.from, to: c.to, level: c.row[h], flights: use.get(k) ?? 0 }));
    const heavy = all.filter((c) => c.level === "heavy");
    const pick = heavy.length ? heavy : all.filter((c) => c.level === "moderate");
    out[h] = pick.sort((a, b) => b.flights - a.flights || a.edge.localeCompare(b.edge));
  }
  return out;
}

export interface BoardRow {
  id: string;
  aircraftId: string;
  callsign: string;
  origin: string;
  destination: string;
  status: "Planned" | "Flying";
  predicted: string;
  p10: string;
  p90: string;
  liveEta: string | null;
  /** minutes late when past the likely range, else null */
  late: number | null;
  /** worst predicted level on the remaining path over now, +15 and +30 min; null without any traffic row */
  worst: TrafficLevel | null;
}

/** One row per active flight, sorted by AI-predicted arrival. */
export function boardRows(snapshot: LiveSnapshot | null, names: Names, coords: Coords): BoardRow[] {
  if (!snapshot) return [];
  const traffic = trafficByCorridor(snapshot);
  const rows = snapshot.flights.map((f): BoardRow => {
    const ac = snapshot.aircraft.find((a) => a.id === f.aircraft_id);
    let worst: TrafficLevel | null = null;
    for (const [a, b] of remainingEdges(f.path, ac, coords)) {
      const row = traffic.get(edgeKey(a, b));
      if (!row) continue;
      for (const h of HORIZON_KEYS) if (worst === null || LEVEL_RANK[row[h]] > LEVEL_RANK[worst]) worst = row[h];
    }
    return {
      id: f.id,
      aircraftId: f.aircraft_id,
      callsign: callsignOf(snapshot, f.aircraft_id),
      origin: name(f.origin, names),
      destination: name(f.destination, names),
      status: ac?.status === "flying" ? "Flying" : "Planned",
      predicted: f.predicted_eta,
      p10: f.predicted_p10,
      p90: f.predicted_p90,
      liveEta: f.live_eta,
      late: lateMinutes(f),
      worst,
    };
  });
  return rows.sort((a, b) => ms(a.predicted) - ms(b.predicted));
}
