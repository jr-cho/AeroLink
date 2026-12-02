/** Basemap style: same-origin PMTiles with a plain-background fallback (ported from the old `shared/map.ts`). */
import { layers as basemapLayers, namedFlavor, type Flavor } from "@protomaps/basemaps";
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

/** Pilot-only palette (measured from the night reference, day assumed). Only used with `look: "pilot"`. */
export const PILOT_LAND = { dark: "#394c64", light: "#f2efe9" } as const;

/** The Protomaps flavor re-colored to the pilot palette (design spec 5.3 night, 5.4 day). */
export function pilotFlavor(flavor: MapFlavor): Flavor {
  const night = flavor === "dark";
  const base = namedFlavor(flavor);
  const c = night
    ? { land: "#394c64", water: "#213781", park: "#005d5a", wood: "#0a5f5c", bldg: "#425b79", minor: "#526176", minorCasing: "#394c64", major: "#526176", majorCasing: "#394c64", highway: "#eda803", highwayCasing: "#394c64", label: "#c8c8cc", halo: "#394c64", poi: "#f6893d", other: "#475a72", railway: "#2d3541", runway: "#526176" }
    : { land: "#f2efe9", water: "#a9c8f0", park: "#cfe3c0", wood: "#c3dbb2", bldg: "#e0ddd6", minor: "#ffffff", minorCasing: "#d8d4cc", major: "#fde7a6", majorCasing: "#e0b94f", highway: "#fde7a6", highwayCasing: "#e0b94f", label: "#4b4b50", halo: "#f2efe9", poi: "#c25a0d", other: "#ffffff", railway: "#b9b5ac", runway: "#d9d5cc" };
  return {
    ...base,
    background: c.land,
    earth: c.land,
    park_a: c.park,
    park_b: c.park,
    wood_a: c.wood,
    wood_b: c.wood,
    water: c.water,
    buildings: c.bldg,
    aerodrome: night ? "#33465d" : "#ebe8e1",
    runway: c.runway,
    other: c.other,
    minor_service: c.minor,
    minor_a: c.minor,
    minor_b: c.minor,
    link: c.minor,
    major: c.major,
    highway: c.highway,
    minor_service_casing: c.minorCasing,
    minor_casing: c.minorCasing,
    link_casing: c.minorCasing,
    major_casing_early: c.majorCasing,
    major_casing_late: c.majorCasing,
    highway_casing_early: c.highwayCasing,
    highway_casing_late: c.highwayCasing,
    bridges_other: c.other,
    bridges_minor: c.minor,
    bridges_link: c.minor,
    bridges_major: c.major,
    bridges_highway: c.highway,
    railway: c.railway,
    roads_label_minor: c.label,
    roads_label_minor_halo: c.halo,
    roads_label_major: c.label,
    roads_label_major_halo: c.halo,
    ocean_label: c.label,
    subplace_label: c.label,
    subplace_label_halo: c.halo,
    city_label: c.label,
    city_label_halo: c.halo,
    state_label: c.label,
    state_label_halo: c.halo,
    address_label: c.label,
    address_label_halo: c.halo,
    pois: { ...(base.pois as Required<NonNullable<Flavor["pois"]>>), tangerine: c.poi, red: c.poi, pink: c.poi },
  };
}

export type MapLook = "default" | "pilot";

export function basemapStyle(hasBasemap: boolean, flavor: MapFlavor = "light", look: MapLook = "default"): StyleSpecification {
  const origin = location.origin;
  const plain = look === "pilot" ? PILOT_LAND[flavor] : flavor === "dark" ? PLAIN_BACKGROUND_DARK : PLAIN_BACKGROUND;
  const base: StyleSpecification = {
    version: 8,
    sources: {},
    layers: [{ id: "background", type: "background", paint: { "background-color": plain } }],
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
    // The pilot look hides the shield and POI icon layers (their sprites are not shipped, they would draw blank boxes).
    layers: [...(basemapLayers("protomaps", look === "pilot" ? pilotFlavor(flavor) : namedFlavor(flavor), { lang: "en" }) as StyleSpecification["layers"])].filter((l) => look !== "pilot" || !["roads_shields", "pois"].includes(l.id)),
  };
}
