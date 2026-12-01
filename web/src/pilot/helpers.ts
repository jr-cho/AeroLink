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

function metres(aLat: number, aLon: number, bLat: number, bLon: number): number {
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
    const d = metres(a.lat, a.lon, s.lat, s.lon);
    if (d < bestD) {
      best = s;
      bestD = d;
    }
  }
  return best;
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
 * Map lines for one route option: an identity line (the option's colour; the recommended one wider) under
 * one narrow line per segment coloured by the congestion predicted at the time the aircraft reaches it.
 */
export function optionLines(option: RouteOption, coords: ReadonlyMap<string, [number, number]>, opts: { selected: boolean; segments?: readonly SegmentCongestion[] }): MapRoute[] {
  const kind = optionKind(option);
  const lines: MapRoute[] = [];
  const path = option.path.map((n) => coords.get(n)).filter((c): c is [number, number] => c !== undefined);
  const base = kind === "recommended" ? 10 : 7;
  if (path.length >= 2) lines.push({ id: `${option.option_id}:base`, coordinates: path, color: OPTION_COLOR[kind], width: opts.selected ? base + 2 : base });
  for (const [i, s] of (opts.segments ?? option.segments).entries()) {
    const a = coords.get(s.from);
    const b = coords.get(s.to);
    if (a && b) lines.push({ id: `${option.option_id}:seg${i}`, coordinates: [a, b], color: TRAFFIC_COLOR[s.level], width: opts.selected ? 5 : 3 });
  }
  return lines;
}

export function siteName(names: ReadonlyMap<string, string>, id: string): string {
  return names.get(id) ?? id;
}

type ResultChosen = FlightResult["chosen"];

/** What the pilot flew, from the two flags on `result.chosen`. */
export function flownLabel(c: Pick<ResultChosen, "is_recommended" | "is_shortest">): string {
  const rec = c.is_recommended;
  const short = c.is_shortest;
  if (rec && short) return "Recommended (also the shortest path)";
  if (rec) return "Recommended";
  if (short) return "Shortest path";
  return "Another option";
}

/** The name of the simulated route, from its role. */
export const ALTERNATIVE_NAME: Record<AlternativeRole, string> = { shortest: "shortest", recommended: "AI-recommended", next_best: "next-best" };

/**
 * The factual sentences for the result card, or null when there was no alternative. `difference_s` = alternative -
 * chosen: positive means the route flown was faster. The comparison is always labelled simulated. The verdict names
 * the two routes only: it never credits or blames "the AI", so a next-best comparison cannot be misread.
 */
export function resultSentences(r: FlightResult): { alternative: string; difference: string } | null {
  const alt = r.alternative;
  if (!alt) return null;
  const name = ALTERNATIVE_NAME[alt.role];
  const d = Math.round(r.difference_s ?? alt.travel_time_s - r.chosen.travel_time_s);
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
