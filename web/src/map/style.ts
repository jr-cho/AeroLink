/** Basemap style: same-origin PMTiles with a plain-background fallback (ported from the old `shared/map.ts`). */
import { layers as basemapLayers, namedFlavor } from "@protomaps/basemaps";
import type { StyleSpecification } from "maplibre-gl";

export const FOCUS_BOUNDS: [[number, number], [number, number]] = [[-82.8, 27.3], [-81.1, 28.8]];
export const PMTILES_PATH = "/basemap/florida.pmtiles";
export const PLAIN_BACKGROUND = "#eef1f5";
export const PLAIN_BACKGROUND_DARK = "#12181f";
/** Protomaps flavor of the basemap: Ops and the pilot by day use `light`; the pilot at night uses `dark`. */
export type MapFlavor = "light" | "dark";

/** True when `/basemap/florida.pmtiles` is really served (not an SPA fallback page or a 404). */
export async function basemapAvailable(): Promise<boolean> {
  try {
    const r = await fetch(PMTILES_PATH, { headers: { Range: "bytes=0-6" } });
    if (!r.ok) return false;
    const head = new TextDecoder().decode((await r.arrayBuffer()).slice(0, 7));
    return head === "PMTiles";
  } catch {
    return false;
  }
}

export function basemapStyle(hasBasemap: boolean, flavor: MapFlavor = "light"): StyleSpecification {
  const origin = location.origin;
  const base: StyleSpecification = {
    version: 8,
    sources: {},
    layers: [{ id: "background", type: "background", paint: { "background-color": flavor === "dark" ? PLAIN_BACKGROUND_DARK : PLAIN_BACKGROUND } }],
  };
  if (!hasBasemap) return base;
  return {
    ...base,
    glyphs: `${origin}/basemap/fonts/{fontstack}/{range}.pbf`,
    sprite: `${origin}/basemap/sprites/v4/light`,
    sources: {
      protomaps: { type: "vector", url: `pmtiles://${origin}${PMTILES_PATH}`, attribution: "Map data from OpenStreetMap and Protomaps" },
    },
    // The protomaps layer list already starts with its own "background" layer (a second one is a duplicate-id error).
    layers: [...(basemapLayers("protomaps", namedFlavor(flavor), { lang: "en" }) as StyleSpecification["layers"])],
  };
}
