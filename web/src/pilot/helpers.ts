/** Pure helpers for the Pilot view (no React): ids, code normalising, geometry, route lines, wording. */
import type { AlternativeRole, Flight, FlightResult, LiveAircraft, NetworkCollection, RouteOption, SegmentCongestion, TrafficLevel } from "../api/types.ts";
import type { MapRoute } from "../map/MapView.tsx";
import { LEVEL_RANK, TRAFFIC_COLOR } from "../shared/colors.ts";
import { fmtDuration } from "../shared/format.ts";

/** A v4 UUID. `crypto.randomUUID` only exists in secure contexts, so fall back to `getRandomValues`. */
export function uuid(): string {
  if (typeof crypto.randomUUID === "function") return crypto.randomUUID();
  const b = crypto.getRandomValues(new Uint8Array(16));
  b[6] = (b[6]! & 0x0f) | 0x40;
  b[8] = (b[8]! & 0x3f) | 0x80;
  const h = [...b].map((x) => x.toString(16).padStart(2, "0")).join("");
  return `${h.slice(0, 8)}-${h.slice(8, 12)}-${h.slice(12, 16)}-${h.slice(16, 20)}-${h.slice(20)}`;
}

/** Pairing codes ignore case, spaces and dashes (the backend does the same). */
export function normalizeCode(raw: string): string {
  return raw.replace(/[^A-Za-z0-9]/g, "").toUpperCase();
}

export interface Site {
  id: string;
  name: string;
  lon: number;
  lat: number;
}

/** The sites an aircraft can fly to (`destination: true`), from `GET /api/network`. */
export function destinationSites(net: NetworkCollection | null): Site[] {
  const out: Site[] = [];
  for (const f of net?.features ?? []) {
    if (f.geometry.type !== "Point" || f.properties.destination !== true || !f.properties.id) continue;
    const [lon, lat] = f.geometry.coordinates as [number, number];
    out.push({ id: f.properties.id, name: f.properties.name ?? f.properties.id, lon, lat });
  }
  return out.sort((a, b) => a.name.localeCompare(b.name));
}

/** Every node (sites and waypoints) as [lon, lat], to draw a route's path. */
export function nodeCoords(net: NetworkCollection | null): Map<string, [number, number]> {
  const m = new Map<string, [number, number]>();
  for (const f of net?.features ?? []) {
    if (f.geometry.type === "Point" && f.properties.id) m.set(f.properties.id, f.geometry.coordinates as [number, number]);
  }
  return m;
}

/** Each corridor/connector's real shape as [lon, lat][], keyed "from|to" in both directions (reversed for "to|from"). */
export function edgeGeometry(net: NetworkCollection | null): Map<string, [number, number][]> {
  const m = new Map<string, [number, number][]>();
  for (const f of net?.features ?? []) {
    const p = f.properties as { from?: string; to?: string };
    if (f.geometry.type !== "LineString" || !p.from || !p.to) continue;
    const line = (f.geometry.coordinates as number[][]).map((c) => [c[0], c[1]] as [number, number]);
    m.set(`${p.from}|${p.to}`, line);
    m.set(`${p.to}|${p.from}`, [...line].reverse());
  }
  return m;
}

let warnedStraight = false;
/**
 * The polyline the aircraft actually flies for a node path: each leg follows its corridor's geometry, not the straight
 * line between the nodes (corridors bend with the highways). Falls back to the straight leg only when no edge exists.
 */
export function pathLine(path: readonly string[], coords: ReadonlyMap<string, [number, number]>, edges?: ReadonlyMap<string, [number, number][]>): [number, number][] {
  const out: [number, number][] = [];
  for (let i = 0; i + 1 < path.length; i++) {
    const a = path[i]!;
    const b = path[i + 1]!;
    let leg = edges?.get(`${a}|${b}`);
    if (!leg) {
      const ca = coords.get(a);
      const cb = coords.get(b);
      if (!ca || !cb) continue;
      if (edges && edges.size > 0 && !warnedStraight) {
        warnedStraight = true;
        console.warn(`route leg ${a} to ${b} has no corridor geometry; drawing it straight`);
      }
      leg = [ca, cb];
    }
    for (const [j, pt] of leg.entries()) if (!(j === 0 && out.length > 0)) out.push(pt);
  }
  return out;
}

function meters(aLat: number, aLon: number, bLat: number, bLon: number): number {
  const dLat = ((bLat - aLat) * Math.PI) / 180;
  const dLon = ((bLon - aLon) * Math.PI) / 180;
  const x = Math.sin(dLat / 2) ** 2 + Math.cos((aLat * Math.PI) / 180) * Math.cos((bLat * Math.PI) / 180) * Math.sin(dLon / 2) ** 2;
  return 2 * 6371000 * Math.asin(Math.sqrt(x));
}

/** The site the aircraft is at (nearest destination site within 3 km), else null. */
export function currentSite(sites: Site[], a: Pick<LiveAircraft, "lat" | "lon"> | null | undefined): Site | null {
  if (!a) return null;
  let best: Site | null = null;
  let bestD = 3000;
  for (const s of sites) {
    const d = meters(a.lat, a.lon, s.lat, s.lon);
    if (d < bestD) {
      best = s;
      bestD = d;
    }
  }
  return best;
}

/** How far ahead the AI predicts traffic (minutes): for the map's corridor colors and the route options' prediction limit. */
export type Horizon = 0 | 15 | 30;
export const HORIZONS: readonly Horizon[] = [0, 15, 30];
export const DEFAULT_HORIZON: Horizon = 15;
export const HORIZON_LABEL: Record<Horizon, string> = { 0: "Now", 15: "15 min", 30: "30 min" };
export const HORIZON_LINE: Record<Horizon, string> = { 0: "Traffic as it is now", 15: "Traffic predicted 15 min ahead", 30: "Traffic predicted 30 min ahead" };
/** The `/api/traffic` field a horizon reads. */
export const HORIZON_FIELD = { 0: "now", 15: "in_15_min", 30: "in_30_min" } as const satisfies Record<Horizon, string>;
const HORIZON_KEY = "aerolink.pilot.horizon";

/** The horizon this screen remembered (default 15 min). Storage may be missing or throw: the default then. */
export function loadHorizon(): Horizon {
  try {
    const raw = localStorage.getItem(HORIZON_KEY);
    return HORIZONS.find((h) => String(h) === raw) ?? DEFAULT_HORIZON;
  } catch {
    return DEFAULT_HORIZON;
  }
}

export function saveHorizon(h: Horizon): void {
  try {
    localStorage.setItem(HORIZON_KEY, String(h));
  } catch {
    // no storage: the choice lasts until the page is reloaded
  }
}

/** While flying the AI picks the horizon: the one nearest the minutes left to the destination (under 7.5 min: now, under 22.5: 15, else 30). */
export function inFlightHorizon(minutesLeft: number): Horizon {
  return minutesLeft < 7.5 ? 0 : minutesLeft < 22.5 ? 15 : 30;
}

export const OPTION_COLOR = { recommended: "#1a73e8", shortest: "#8430ce", other: "#e8710a" } as const;
export type OptionKind = keyof typeof OPTION_COLOR;
export const optionKind = (o: RouteOption): OptionKind => (o.is_recommended ? "recommended" : o.is_shortest ? "shortest" : "other");

export function worstLevel(segments: readonly SegmentCongestion[]): TrafficLevel {
  let w: TrafficLevel = "low";
  for (const s of segments) if (LEVEL_RANK[s.level] > LEVEL_RANK[w]) w = s.level;
  return w;
}

/**
 * Map lines for one route option: an identity line (the option's color; the recommended one wider) under
 * one narrow line per segment colored by the congestion predicted at the time the aircraft reaches it.
 */
export function optionLines(option: RouteOption, coords: ReadonlyMap<string, [number, number]>, opts: { selected: boolean; segments?: readonly SegmentCongestion[]; edges?: ReadonlyMap<string, [number, number][]> }): MapRoute[] {
  const kind = optionKind(option);
  const lines: MapRoute[] = [];
  const path = pathLine(option.path, coords, opts.edges);
  const base = kind === "recommended" ? 10 : 7;
  if (path.length >= 2) lines.push({ id: `${option.option_id}:base`, coordinates: path, color: OPTION_COLOR[kind], width: opts.selected ? base + 2 : base, role: "base", selected: opts.selected, kind });
  for (const [i, s] of (opts.segments ?? option.segments).entries()) {
    const leg = pathLine([s.from, s.to], coords, opts.edges);
    if (leg.length >= 2) lines.push({ id: `${option.option_id}:seg${i}`, coordinates: leg, color: TRAFFIC_COLOR[s.level], width: opts.selected ? 5 : 3, role: "seg", selected: opts.selected, kind });
  }
  return lines;
}

/** Up to `n` destination sites for the Favorites card: the aircraft's home site first (when it is not where it is now), then the nearest others. */
export function favoriteSites(sites: readonly Site[], from: Pick<LiveAircraft, "lat" | "lon"> | null | undefined, homeId: string | null, originId: string | null, n = 3): Site[] {
  const others = sites.filter((s) => s.id !== originId);
  const dist = (s: Site) => (from ? meters(from.lat, from.lon, s.lat, s.lon) : 0);
  const sorted = [...others].sort((a, b) => dist(a) - dist(b));
  const home = others.find((s) => s.id === homeId);
  return (home ? [home, ...sorted.filter((s) => s.id !== home.id)] : sorted).slice(0, n);
}

/** The short name for a tile: the text before " (", without a trailing " Airport". */
export function shortSiteName(name: string): string {
  return name.split(" (")[0]!.replace(/ Airport$/, "").trim() || name;
}

export function siteName(names: ReadonlyMap<string, string>, id: string): string {
  return names.get(id) ?? id;
}

type ResultChosen = FlightResult["chosen"];

/** What the pilot flew, from the two flags on `result.chosen`. */
export function flownLabel(c: Pick<ResultChosen, "is_recommended" | "is_shortest">, role?: AlternativeRole | null): string {
  if (role === "original") return "Rerouted in flight";
  const rec = c.is_recommended;
  const short = c.is_shortest;
  if (rec && short) return "Recommended (also the shortest path)";
  if (rec) return "Recommended";
  if (short) return "Shortest path";
  return "Another option";
}

/** The name of the simulated route, from its role. */
export const ALTERNATIVE_NAME: Record<AlternativeRole, string> = { shortest: "shortest", recommended: "AI-recommended", next_best: "next-best", original: "original" };

/**
 * The factual sentences for the result card, or null when there was no alternative. `difference_s` = alternative -
 * chosen: positive means the route flown was faster. The comparison is always labeled simulated. The verdict names
 * the two routes only: it never credits or blames "the AI", so a next-best comparison cannot be misread.
 */
export function resultSentences(r: FlightResult): { alternative: string; difference: string } | null {
  const alt = r.alternative;
  if (!alt) return null;
  const name = ALTERNATIVE_NAME[alt.role];
  const d = Math.round(r.difference_s ?? alt.travel_time_s - r.chosen.travel_time_s);
  if (alt.role === "original") {
    const alternative = `On your original route this flight would have taken ${fmtDuration(alt.travel_time_s)} (simulated).`;
    const m = Math.round(Math.abs(d) / 60);
    const difference = d > 0 && m >= 1 ? `Switching saved about ${m} min (simulated comparison).` : d < 0 && m >= 1 ? `Switching cost about ${m} min (simulated comparison).` : "Switching made no difference (simulated comparison).";
    return { alternative, difference };
  }
  const alternative = `On the ${name} route this flight would have taken ${fmtDuration(alt.travel_time_s)} (simulated).`;
  let difference: string;
  if (d > 0) difference = `The route flown was ${fmtDuration(d)} faster than the ${name} route (simulated comparison).`;
  else if (d < 0) difference = `The route flown was ${fmtDuration(-d)} slower than the ${name} route (simulated comparison).`;
  else difference = `The route flown took the same time as the ${name} route (simulated comparison).`;
  return { alternative, difference };
}

/** Seconds the live ETA is later (+) or earlier (-) than the ETA predicted at selection. */
export function etaShift(f: Pick<Flight, "predicted_eta" | "live_eta">): number | null {
  if (!f.live_eta) return null;
  return Math.round((new Date(f.live_eta).getTime() - new Date(f.predicted_eta).getTime()) / 1000);
}
