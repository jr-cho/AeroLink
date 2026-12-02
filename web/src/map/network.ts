/** Helpers over `GET /api/network`. */
import type { NetworkCollection, TrafficEdge, TrafficLevel } from "../api/types.ts";
import { LEVEL_RANK } from "../shared/colors.ts";

export const edgeKey = (a: string, b: string): string => (a < b ? `${a}|${b}` : `${b}|${a}`);

export interface NetworkIndex {
  names: Map<string, string>;
  /** Sites to draw: only `destination: true` nodes (the 6 eVTOL sites). */
  sites: GeoJSON.Feature<GeoJSON.Point>[];
  waypoints: GeoJSON.Feature<GeoJSON.Point>[];
  lines: GeoJSON.Feature<GeoJSON.LineString>[];
}

export function indexNetwork(net: NetworkCollection | null): NetworkIndex {
  const out: NetworkIndex = { names: new Map(), sites: [], waypoints: [], lines: [] };
  for (const f of net?.features ?? []) {
    const p = f.properties;
    if (f.geometry.type === "Point") {
      const feat = f as GeoJSON.Feature<GeoJSON.Point>;
      if (p.id) out.names.set(p.id, p.name ?? p.id);
      if (p.destination === true) out.sites.push(feat);
      else if (p.id?.startsWith("wp-")) out.waypoints.push(feat);
    } else if (f.geometry.type === "LineString") {
      out.lines.push(f as GeoJSON.Feature<GeoJSON.LineString>);
    }
  }
  return out;
}

/** Worst level per corridor (either direction) at the chosen horizon. */
export function corridorLevels(edges: TrafficEdge[], horizon: "now" | "in_15_min" | "in_30_min"): Map<string, TrafficLevel> {
  const m = new Map<string, TrafficLevel>();
  for (const e of edges) {
    const [a, b] = e.edge.split("->");
    if (!a || !b) continue;
    const k = edgeKey(a, b);
    const lv = e[horizon];
    const cur = m.get(k);
    if (!cur || LEVEL_RANK[lv] > LEVEL_RANK[cur]) m.set(k, lv);
  }
  return m;
}
