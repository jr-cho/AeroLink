/** Pure helpers for the guidance view (maneuver card, trip bar, road pill): where the aircraft is on its route and what comes next. */
import type { NetworkCollection } from "../api/types.ts";
import { edgeKey } from "../map/network.ts";
import { M_PER_NM } from "../shared/format.ts";

export interface PathNode {
  id: string;
  lon: number;
  lat: number;
}

const rad = (d: number) => (d * Math.PI) / 180;

export function haversineM(a: { lat: number; lon: number }, b: { lat: number; lon: number }): number {
  const dLat = rad(b.lat - a.lat);
  const dLon = rad(b.lon - a.lon);
  const x = Math.sin(dLat / 2) ** 2 + Math.cos(rad(a.lat)) * Math.cos(rad(b.lat)) * Math.sin(dLon / 2) ** 2;
  return 2 * 6371000 * Math.asin(Math.sqrt(x));
}

/** Initial bearing from a to b, 0 to 360 degrees. */
export function bearingDeg(a: { lat: number; lon: number }, b: { lat: number; lon: number }): number {
  const dLon = rad(b.lon - a.lon);
  const y = Math.sin(dLon) * Math.cos(rad(b.lat));
  const x = Math.cos(rad(a.lat)) * Math.sin(rad(b.lat)) - Math.sin(rad(a.lat)) * Math.cos(rad(b.lat)) * Math.cos(dLon);
  return ((Math.atan2(y, x) * 180) / Math.PI + 360) % 360;
}

/** Signed difference b - a in (-180, 180]. */
export function angleDelta(a: number, b: number): number {
  const d = (((b - a) % 360) + 540) % 360 - 180;
  return d === -180 ? 180 : d;
}

const SHORT = ["N", "NE", "E", "SE", "S", "SW", "W", "NW"] as const;
const LONG = ["North", "Northeast", "East", "Southeast", "South", "Southwest", "West", "Northwest"] as const;
const idx = (b: number) => Math.round((((b % 360) + 360) % 360) / 45) % 8;
export const cardinalShort = (b: number): (typeof SHORT)[number] => SHORT[idx(b)]!;
export const cardinalLong = (b: number): (typeof LONG)[number] => LONG[idx(b)]!;

export type Turn = "straight" | "bear-left" | "bear-right" | "turn-left" | "turn-right";

/** Design spec 7.7: under 20 degrees straight on, 20 to 60 bear, over 60 turn (no U-turn: over 135 is the same turn). */
export function turnKind(delta: number): Turn {
  const a = Math.abs(delta);
  if (a < 20) return "straight";
  const right = delta > 0;
  if (a < 60) return right ? "bear-right" : "bear-left";
  return right ? "turn-right" : "turn-left";
}

export const TURN_WORD: Record<Turn, string> = { straight: "Straight", "bear-left": "Bear left", "bear-right": "Bear right", "turn-left": "Turn left", "turn-right": "Turn right" };

export function pathNodes(path: readonly string[], coords: ReadonlyMap<string, [number, number]>): PathNode[] {
  const out: PathNode[] = [];
  for (const id of path) {
    const c = coords.get(id);
    if (c) out.push({ id, lon: c[0], lat: c[1] });
  }
  return out;
}

export interface Progress {
  /** the aircraft is on the leg `nodes[leg]` to `nodes[leg + 1]` */
  leg: number;
  prev: PathNode;
  next: PathNode;
  /** the node after `next`; null when `next` is the destination */
  after: PathNode | null;
  toNextM: number;
  remainingM: number;
  /** bearing of the current leg */
  bearingIn: number;
  /** bearing of the leg after the next node; null at the destination */
  bearingOut: number | null;
}

/** Position of `p` on the segment a-b as t in [0, 1] and the distance to it, on a local flat projection (meters). */
function onSegment(a: PathNode, b: PathNode, p: { lat: number; lon: number }): { t: number; d: number } {
  const k = Math.cos(rad(a.lat));
  const ax = a.lon * k;
  const bx = b.lon * k;
  const px = p.lon * k;
  const dx = bx - ax;
  const dy = b.lat - a.lat;
  const len2 = dx * dx + dy * dy;
  const t = len2 === 0 ? 0 : Math.max(0, Math.min(1, ((px - ax) * dx + (p.lat - a.lat) * dy) / len2));
  const proj = { lat: a.lat + dy * t, lon: (ax + dx * t) / k };
  return { t, d: haversineM(p, proj) };
}

export function progress(nodes: readonly PathNode[], pos: { lat: number; lon: number }): Progress | null {
  if (nodes.length < 2) return null;
  let best = 0;
  let bestD = Infinity;
  let bestT = 0;
  for (let i = 0; i < nodes.length - 1; i++) {
    const s = onSegment(nodes[i]!, nodes[i + 1]!, pos);
    if (s.d < bestD - 1) {
      best = i;
      bestD = s.d;
      bestT = s.t;
    }
  }
  // Standing on a node counts as having passed it.
  if (bestT >= 0.98 && best < nodes.length - 2) best += 1;
  const prev = nodes[best]!;
  const next = nodes[best + 1]!;
  const after = nodes[best + 2] ?? null;
  const toNextM = haversineM(pos, next);
  let remainingM = toNextM;
  for (let i = best + 1; i < nodes.length - 1; i++) remainingM += haversineM(nodes[i]!, nodes[i + 1]!);
  return { leg: best, prev, next, after, toNextM, remainingM, bearingIn: bearingDeg(prev, next), bearingOut: after ? bearingDeg(next, after) : null };
}

/** `highway` ("I-4", "US-27", "SR-60") per corridor, by `edgeKey(from, to)`. Connectors have none. */
export function corridorHighways(net: NetworkCollection | null): Map<string, string> {
  const m = new Map<string, string>();
  for (const f of net?.features ?? []) {
    const p = f.properties;
    if (f.geometry.type === "LineString" && p.highway && p.from && p.to) m.set(edgeKey(p.from, p.to), p.highway);
  }
  return m;
}

export type Shield = { kind: "interstate" | "us" | "sr"; num: string } | { kind: "other"; label: string };

/** "I-4" is an Interstate, "US-27" a US route, "SR-60" a state road; anything else is shown as its plain label. */
export function parseShield(highway: string): Shield {
  const m = /^(I|US|SR)-(\d+)\b/i.exec(highway.trim());
  if (!m) return { kind: "other", label: highway };
  const k = m[1]!.toUpperCase();
  return { kind: k === "I" ? "interstate" : k === "US" ? "us" : "sr", num: m[2]! };
}

/** Distance to the next waypoint: feet (nearest 100) under half a nautical mile, "Now" under 100 ft, else NM. */
export function fmtLegDistance(m: number): { value: string; unit: string } {
  if (m >= 0.5 * M_PER_NM) {
    const nm = m / M_PER_NM;
    return { value: nm < 10 ? nm.toFixed(1) : String(Math.round(nm)), unit: "NM" };
  }
  const ft = Math.round((m * 3.28084) / 100) * 100;
  return ft < 100 ? { value: "Now", unit: "" } : { value: String(ft), unit: "ft" };
}

/** Trip distance (design spec 7.8): one decimal under 10 NM. */
export function fmtTripNm(m: number): string {
  const nm = m / M_PER_NM;
  return nm < 10 ? nm.toFixed(1) : String(Math.round(nm));
}

/** Clock time for the trip bar: "4:25", no am/pm (the word "arrival" follows). */
export function fmtClockShort(t: string): string {
  const d = new Date(t);
  if (Number.isNaN(d.getTime())) return "unknown";
  return d
    .toLocaleTimeString([], { hour: "numeric", minute: "2-digit" })
    .replace(/\s?[AP]M$/i, "")
    .trim();
}

export function minutesUntil(t: string, nowMs: number): number {
  const ms = new Date(t).getTime() - nowMs;
  return Number.isNaN(ms) ? 0 : Math.max(0, Math.ceil(ms / 60000));
}

export interface Guide {
  progress: Progress;
  /** what the next waypoint asks for; "arrive" at the destination */
  arrow: Turn | "arrive";
  word: string;
  /** highway of the leg after the next waypoint (the shield), null on connectors and at the destination */
  nextHighway: string | null;
  /** the direction word of the leg after the next waypoint ("East"), null at the destination */
  direction: string | null;
  area: string;
  /** the highway the aircraft is on now, and its direction ("I-4 N") */
  roadName: string | null;
}

export function buildGuide(path: readonly string[], coords: ReadonlyMap<string, [number, number]>, highways: ReadonlyMap<string, string>, names: ReadonlyMap<string, string>, pos: { lat: number; lon: number }): Guide | null {
  const nodes = pathNodes(path, coords);
  const p = progress(nodes, pos);
  if (!p) return null;
  const arriving = p.after === null;
  const arrow: Turn | "arrive" = arriving ? "arrive" : turnKind(angleDelta(p.bearingIn, p.bearingOut ?? p.bearingIn));
  const here = highways.get(edgeKey(p.prev.id, p.next.id)) ?? null;
  return {
    progress: p,
    arrow,
    word: arrow === "arrive" ? "Arriving" : TURN_WORD[arrow],
    nextHighway: p.after ? (highways.get(edgeKey(p.next.id, p.after.id)) ?? null) : null,
    direction: p.bearingOut === null ? null : cardinalLong(p.bearingOut),
    area: names.get(p.next.id) ?? p.next.id,
    roadName: here ? `${here} ${cardinalShort(p.bearingIn)}` : null,
  };
}
