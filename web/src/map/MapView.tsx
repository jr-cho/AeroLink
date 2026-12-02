/**
 * The shared map (Ops here, Pilot in EPIC-07): basemap + corridors colored by traffic level + sites + aircraft +
 * optional route lines. maplibre-gl is used directly. With no basemap present it draws the overlays on a plain
 * background. `window.__map` is a test hook (Playwright reads the sources through it).
 */
import * as maplibregl from "maplibre-gl";
import type { GeoJSONSource, Map as MlMap } from "maplibre-gl";
import "maplibre-gl/dist/maplibre-gl.css";
import workerUrl from "maplibre-gl/dist/maplibre-gl-worker.mjs?worker&url";
import { Protocol } from "pmtiles";
import { useEffect, useMemo, useRef, useState } from "react";
import type { LiveAircraft, NetworkCollection, TrafficLevel } from "../api/types.ts";
import { AIRCRAFT_COLOR, NO_DATA_COLOR, TRAFFIC_COLOR } from "../shared/colors.ts";
import { edgeKey, indexNetwork } from "./network.ts";
import { basemapAvailable, basemapStyle, FOCUS_BOUNDS, type MapFlavor, type MapLook } from "./style.ts";

export interface MapRoute {
  id: string;
  /** [lon, lat] pairs */
  coordinates: [number, number][];
  color: string;
  width?: number;
  /** Pilot look only: `base` is the route itself, `seg` a leg colored by its predicted traffic (drawn as a halo under the route). */
  role?: "base" | "seg";
  /** Pilot look only: the route the pilot has selected (or is flying). */
  selected?: boolean;
  /** Pilot look only: which option the line belongs to, so an unselected shortest path can be drawn gray. */
  kind?: "recommended" | "shortest" | "other";
}

export interface MapViewProps {
  network: NetworkCollection | null;
  aircraft?: readonly LiveAircraft[];
  /** Corridor level by `edgeKey(from, to)`; corridors missing from the map are drawn gray. */
  corridorLevels?: ReadonlyMap<string, TrafficLevel>;
  routes?: readonly MapRoute[];
  selectedAircraftId?: string | null;
  onSelectAircraft?: (id: string | null) => void;
  /** Called once the style has loaded; `hasBasemap` is false on the plain-background fallback. */
  onReady?: (info: { hasBasemap: boolean }) => void;
  /** Basemap flavor, read once when the map is created (remount to change it). Default `light`. */
  flavor?: MapFlavor;
  /** `pilot`: the CarPlay-style look (palette, route casing, puck, no labels on aircraft). Read once; the default is untouched. */
  look?: MapLook;
  /** Called with the map once it is ready (and with null when it is removed). */
  onMap?: (map: MlMap | null) => void;
  className?: string;
  ariaLabel?: string;
}

const EMPTY: GeoJSON.FeatureCollection = { type: "FeatureCollection", features: [] };
let protocolRegistered = false;

/** A white navigation chevron (24 px at 2x), pointing up. */
function chevronImage(): ImageData {
  const size = 48;
  const c = document.createElement("canvas");
  c.width = c.height = size;
  const g = c.getContext("2d")!;
  g.translate(size / 2, size / 2);
  g.beginPath();
  g.moveTo(0, -16);
  g.lineTo(12, 13);
  g.lineTo(0, 6);
  g.lineTo(-12, 13);
  g.closePath();
  g.fillStyle = "#ffffff";
  g.fill();
  return g.getImageData(0, 0, size, size);
}

/** Pilot look: size the aircraft puck (disc radius in px). */
export function setPuckSize(m: MlMap, r: number): void {
  if (!m.getLayer("aircraft-puck")) return;
  m.setPaintProperty("aircraft-puck", "circle-radius", ["case", ["==", ["get", "selected"], 1], r, Math.max(4, r * 0.4)]);
  m.setPaintProperty("aircraft-shadow", "circle-radius", r + 4);
  m.setLayoutProperty("aircraft-symbol", "icon-size", r / 12);
}

function planeImage(color: string): ImageData {
  const size = 48;
  const c = document.createElement("canvas");
  c.width = c.height = size;
  const g = c.getContext("2d")!;
  g.translate(size / 2, size / 2);
  g.beginPath();
  g.moveTo(0, -17);
  g.lineTo(11, 14);
  g.lineTo(0, 8);
  g.lineTo(-11, 14);
  g.closePath();
  g.fillStyle = color;
  g.fill();
  g.lineWidth = 3;
  g.strokeStyle = "#ffffff";
  g.stroke();
  return g.getImageData(0, 0, size, size);
}


const TRAFFIC_MATCH = (c: Record<TrafficLevel, string>, none: string) => ["match", ["get", "level"], "low", c.low, "moderate", c.moderate, "heavy", c.heavy, none] as unknown as maplibregl.ExpressionSpecification;
const zoomWidth = (a: number, b: number, c: number) => ["interpolate", ["linear"], ["zoom"], 8, a, 11, b, 14, c] as unknown as maplibregl.ExpressionSpecification;

function addDefaultLayers(m: MlMap, hasBasemap: boolean) {
  m.addLayer({ id: "corridor-casing", type: "line", source: "corridors", filter: ["==", ["get", "kind"], "corridor"], paint: { "line-color": "#ffffff", "line-width": 9, "line-opacity": 0.85 } });
  m.addLayer({
    id: "corridor-line",
    type: "line",
    source: "corridors",
    filter: ["==", ["get", "kind"], "corridor"],
    layout: { "line-cap": "round", "line-join": "round" },
    paint: { "line-color": TRAFFIC_MATCH(TRAFFIC_COLOR, NO_DATA_COLOR), "line-width": 5 },
  });
  m.addLayer({ id: "connector-line", type: "line", source: "corridors", filter: ["!=", ["get", "kind"], "corridor"], paint: { "line-color": NO_DATA_COLOR, "line-width": 1.5, "line-dasharray": [2, 2] } });
  m.addLayer({
    id: "route-line",
    type: "line",
    source: "routes",
    layout: { "line-cap": "round", "line-join": "round" },
    paint: { "line-color": ["get", "color"], "line-width": ["get", "width"], "line-opacity": 0.95 },
  });
  m.addLayer({ id: "waypoint-dot", type: "circle", source: "waypoints", paint: { "circle-radius": 3, "circle-color": "#ffffff", "circle-stroke-color": "#5f6c7b", "circle-stroke-width": 1.5 } });
  m.addLayer({ id: "site-dot", type: "circle", source: "sites", paint: { "circle-radius": 8, "circle-color": "#0b1b33", "circle-stroke-color": "#ffffff", "circle-stroke-width": 3 } });
  if (hasBasemap) {
    m.addLayer({ id: "site-label", type: "symbol", source: "sites", layout: { "text-field": ["get", "name"], "text-font": ["Noto Sans Medium"], "text-size": 12, "text-offset": [0, 1.4], "text-anchor": "top" }, paint: { "text-color": "#0b1b33", "text-halo-color": "#ffffff", "text-halo-width": 1.6 } });
  }
  m.addLayer({
    id: "aircraft-symbol",
    type: "symbol",
    source: "aircraft",
    layout: {
      "icon-image": ["concat", "plane-", ["get", "status"]],
      "icon-rotate": ["get", "heading"],
      "icon-rotation-alignment": "map",
      "icon-allow-overlap": true,
      "icon-ignore-placement": true,
      "icon-size": ["case", ["==", ["get", "selected"], 1], 1.8, 1.35],
    },
    paint: { "icon-opacity": ["case", ["==", ["get", "kind"], "sim"], 0.75, 1] },
  });
  if (hasBasemap) {
    m.addLayer({ id: "aircraft-label", type: "symbol", source: "aircraft", layout: { "text-field": ["get", "callsign"], "text-font": ["Noto Sans Regular"], "text-size": 11, "text-offset": [0, 1.5], "text-anchor": "top", "text-optional": true }, paint: { "text-color": "#1f2d3d", "text-halo-color": "#ffffff", "text-halo-width": 1.4 } });
  }
}

/** Pilot look: traffic-colored corridors, a cased blue route over a traffic halo, site discs, the aircraft as a puck (design spec 6). */
function addPilotLayers(m: MlMap, hasBasemap: boolean, night: boolean) {
  const traffic: Record<TrafficLevel, string> = night ? { low: "#30c75e", moderate: "#ffb020", heavy: "#ff5247" } : TRAFFIC_COLOR;
  const card = night ? "#1e1f20" : "#ffffff";
  const noData = night ? "#6b7a8e" : "#9aa7b5";
  const ink = night ? "#c8c8cc" : "#4b4b50";
  const halo = night ? "#394c64" : "#f2efe9";
  const active = { core: "#0b84ff", casing: night ? "#7dbcff" : "#9ccbff", band: night ? "#4da3ff" : "#5aa0ff" };
  const alt = { core: night ? "#6f8fb8" : "#8aa6cf", casing: card, short: night ? "#8e8e93" : "#9a9aa0" };
  const isSeg: maplibregl.ExpressionSpecification = ["==", ["get", "role"], "seg"];
  const isBase: maplibregl.ExpressionSpecification = ["==", ["get", "role"], "base"];
  const isActive: maplibregl.ExpressionSpecification = ["==", ["get", "selected"], 1];
  const casingW = zoomWidth(19, 30, 52);
  const coreW = zoomWidth(15, 24, 44);
  const altCasingW = zoomWidth(9, 13, 24);
  const altCoreW = zoomWidth(6, 9, 18);
  const round = { "line-cap": "round", "line-join": "round" } as const;

  m.addLayer({ id: "corridor-casing", type: "line", source: "corridors", filter: ["==", ["get", "kind"], "corridor"], layout: round, paint: { "line-color": card, "line-width": zoomWidth(8, 11, 17), "line-opacity": 0.95 } });
  m.addLayer({ id: "corridor-line", type: "line", source: "corridors", filter: ["==", ["get", "kind"], "corridor"], layout: round, paint: { "line-color": TRAFFIC_MATCH(traffic, noData), "line-width": zoomWidth(5, 8, 14) } });
  m.addLayer({ id: "connector-line", type: "line", source: "corridors", filter: ["!=", ["get", "kind"], "corridor"], paint: { "line-color": noData, "line-width": 1.5, "line-dasharray": [2, 2] } });
  // The predicted traffic per leg, as a halo a little wider than the route's casing.
  m.addLayer({
    id: "route-halo",
    type: "line",
    source: "routes",
    filter: isSeg,
    layout: round,
    paint: { "line-color": ["get", "color"], "line-width": ["interpolate", ["linear"], ["zoom"], 8, ["case", isActive, 25, 14], 11, ["case", isActive, 36, 19], 14, ["case", isActive, 58, 30]] },
  });
  const notActive: maplibregl.ExpressionSpecification = ["!=", ["get", "selected"], 1];
  // Alternatives first (thinner, lighter), then the active route on top: casing, core.
  m.addLayer({ id: "route-casing-alt", type: "line", source: "routes", filter: ["all", isBase, notActive], layout: round, paint: { "line-color": alt.casing, "line-width": altCasingW } });
  m.addLayer({ id: "route-line-alt", type: "line", source: "routes", filter: ["all", isBase, notActive], layout: round, paint: { "line-color": ["case", ["==", ["get", "kind"], "shortest"], alt.short, alt.core], "line-width": altCoreW } });
  m.addLayer({ id: "route-casing", type: "line", source: "routes", filter: ["all", isBase, isActive], layout: round, paint: { "line-color": active.casing, "line-width": casingW } });
  m.addLayer({ id: "route-line", type: "line", source: "routes", filter: ["all", isBase, isActive], layout: round, paint: { "line-color": active.core, "line-width": coreW } });
  m.addLayer({ id: "route-highlight", type: "line", source: "routes", filter: ["all", isBase, isActive], layout: round, paint: { "line-color": active.band, "line-opacity": 0.6, "line-width": zoomWidth(4.5, 7, 13) } });
  m.addLayer({ id: "waypoint-dot", type: "circle", source: "waypoints", paint: { "circle-radius": 2.5, "circle-color": card, "circle-stroke-color": ink, "circle-stroke-width": 1.2, "circle-opacity": 0.9 } });
  m.addLayer({ id: "site-dot", type: "circle", source: "sites", paint: { "circle-radius": 8, "circle-color": "#af6c38", "circle-stroke-color": "#ffffff", "circle-stroke-width": 2.5 } });
  if (hasBasemap) {
    m.addLayer({ id: "site-label", type: "symbol", source: "sites", layout: { "text-field": ["get", "name"], "text-font": ["Noto Sans Medium"], "text-size": 13, "text-offset": [0, 1.3], "text-anchor": "top" }, paint: { "text-color": night ? "#f6893d" : "#c25a0d", "text-halo-color": halo, "text-halo-width": 1.6 } });
  }
  const own: maplibregl.ExpressionSpecification = ["==", ["get", "selected"], 1];
  const flyingOwn: maplibregl.ExpressionSpecification = ["all", own, ["==", ["get", "status"], "flying"]];
  // The aircraft as a navigation puck: a soft shadow, a blue disc with a ring (white in flight) and a white chevron. The radius is set
  // from the screen's design unit by the pilot screen (see `setPuckSize`).
  m.addImage("puck-chevron", chevronImage(), { pixelRatio: 2 });
  m.addLayer({ id: "aircraft-shadow", type: "circle", source: "aircraft", filter: own, paint: { "circle-radius": 18, "circle-color": "#000000", "circle-opacity": 0.35, "circle-blur": 0.8, "circle-translate": [0, 2], "circle-pitch-alignment": "map", "circle-pitch-scale": "viewport" } });
  m.addLayer({
    id: "aircraft-puck",
    type: "circle",
    source: "aircraft",
    paint: {
      "circle-radius": ["case", own, 14, 5],
      "circle-color": ["case", own, "#0b84ff", "#8e8e93"],
      "circle-stroke-color": ["case", flyingOwn, "#ffffff", "#c8c8cc"],
      "circle-stroke-width": ["case", own, 3.5, 2],
      "circle-pitch-alignment": "map",
      "circle-pitch-scale": "viewport",
    },
  });
  m.addLayer({
    id: "aircraft-symbol",
    type: "symbol",
    source: "aircraft",
    filter: flyingOwn,
    layout: { "icon-image": "puck-chevron", "icon-rotate": ["get", "heading"], "icon-rotation-alignment": "map", "icon-pitch-alignment": "map", "icon-allow-overlap": true, "icon-ignore-placement": true, "icon-size": 1 },
  });
  try {
    m.setSky({
      "sky-color": night ? "#284e7d" : "#cfe3ff",
      "horizon-color": night ? "#3d5a8c" : "#9ec1ee",
      "fog-color": night ? "#3d5a8c" : "#cfe3ff",
      "sky-horizon-blend": 0.6,
      "horizon-fog-blend": 0.4,
      "fog-ground-blend": 0.6,
    });
  } catch {
    /* sky is optional */
  }
}

export function MapView({ network, aircraft = [], corridorLevels, routes = [], selectedAircraftId = null, onSelectAircraft, onReady, flavor = "light", look = "default", onMap, className, ariaLabel = "Map" }: MapViewProps) {
  const container = useRef<HTMLDivElement>(null);
  const [map, setMap] = useState<MlMap | null>(null);
  const onSelect = useRef(onSelectAircraft);
  onSelect.current = onSelectAircraft;
  const ready = useRef(onReady);
  ready.current = onReady;
  const mapCb = useRef(onMap);
  mapCb.current = onMap;

  // Create the map once.
  useEffect(() => {
    const el = container.current;
    if (!el) return;
    let canceled = false;
    let created: MlMap | null = null;
    (async () => {
      if (!protocolRegistered) {
        maplibregl.setWorkerUrl(workerUrl);
        maplibregl.addProtocol("pmtiles", new Protocol().tile);
        protocolRegistered = true;
      }
      const hasBasemap = await basemapAvailable();
      if (canceled) return;
      const m = new maplibregl.Map({
        container: el,
        style: basemapStyle(hasBasemap, flavor, look),
        ...(look === "pilot" ? { maxPitch: 60 } : {}),
        bounds: FOCUS_BOUNDS,
        fitBoundsOptions: { padding: 24 },
        attributionControl: false,
        canvasContextAttributes: { antialias: true },
      });
      created = m;
      (window as unknown as { __map?: MlMap }).__map = m;
      await new Promise<void>((res) => (m.loaded() ? res() : m.once("load", () => res())));
      if (canceled) return;
      for (const status of Object.keys(AIRCRAFT_COLOR) as (keyof typeof AIRCRAFT_COLOR)[]) m.addImage(`plane-${status}`, planeImage(AIRCRAFT_COLOR[status]), { pixelRatio: 2 });
      for (const id of ["corridors", "routes", "sites", "waypoints", "aircraft"]) m.addSource(id, { type: "geojson", data: EMPTY });
      if (look === "pilot") addPilotLayers(m, hasBasemap, flavor === "dark");
      else addDefaultLayers(m, hasBasemap);
      m.on("click", "aircraft-symbol", (e) => {
        const id = e.features?.[0]?.properties?.id;
        if (typeof id === "string") onSelect.current?.(id);
      });
      m.on("click", (e) => {
        if (!m.queryRenderedFeatures(e.point, { layers: ["aircraft-symbol"] }).length) onSelect.current?.(null);
      });
      m.on("mouseenter", "aircraft-symbol", () => (m.getCanvas().style.cursor = "pointer"));
      m.on("mouseleave", "aircraft-symbol", () => (m.getCanvas().style.cursor = ""));
      setMap(m);
      mapCb.current?.(m);
      ready.current?.({ hasBasemap });
    })();
    return () => {
      canceled = true;
      created?.remove();
      mapCb.current?.(null);
      setMap(null);
    };
  }, []);

  const index = useMemo(() => indexNetwork(network), [network]);

  useEffect(() => {
    if (!map) return;
    (map.getSource("sites") as GeoJSONSource).setData({ type: "FeatureCollection", features: index.sites.map((f) => ({ ...f, properties: { ...f.properties, name: f.properties?.name ?? f.properties?.id } })) });
    (map.getSource("waypoints") as GeoJSONSource).setData({ type: "FeatureCollection", features: index.waypoints });
  }, [map, index]);

  useEffect(() => {
    if (!map) return;
    const features = index.lines.map((f) => {
      const p = f.properties as { from?: string; to?: string; kind?: string };
      const level = p.from && p.to ? corridorLevels?.get(edgeKey(p.from, p.to)) : undefined;
      return { ...f, properties: { ...f.properties, kind: p.kind ?? "corridor", level: level ?? "none" } };
    });
    (map.getSource("corridors") as GeoJSONSource).setData({ type: "FeatureCollection", features });
  }, [map, index, corridorLevels]);

  useEffect(() => {
    if (!map) return;
    (map.getSource("aircraft") as GeoJSONSource).setData({
      type: "FeatureCollection",
      features: aircraft.map((a) => ({
        type: "Feature",
        geometry: { type: "Point", coordinates: [a.lon, a.lat] },
        properties: { id: a.id, callsign: a.callsign, status: a.status, kind: a.kind, heading: a.heading_deg, selected: a.id === selectedAircraftId ? 1 : 0 },
      })),
    });
  }, [map, aircraft, selectedAircraftId]);

  useEffect(() => {
    if (!map) return;
    (map.getSource("routes") as GeoJSONSource).setData({
      type: "FeatureCollection",
      features: routes.map((r) => ({ type: "Feature", geometry: { type: "LineString", coordinates: r.coordinates }, properties: { id: r.id, color: r.color, width: r.width ?? 5, role: r.role ?? "base", selected: r.selected ? 1 : 0, kind: r.kind ?? "other" } })),
    });
  }, [map, routes]);

  return <div ref={container} className={`map ${className ?? ""}`} role="region" aria-label={ariaLabel} data-testid="map" data-ready={map ? "1" : "0"} data-flavor={flavor} />;
}
