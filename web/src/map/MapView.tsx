/**
 * The shared map (Ops here, Pilot in EPIC-07): basemap + corridors coloured by traffic level + sites + aircraft +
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
import { basemapAvailable, basemapStyle, FOCUS_BOUNDS, type MapFlavor } from "./style.ts";

export interface MapRoute {
  id: string;
  /** [lon, lat] pairs */
  coordinates: [number, number][];
  color: string;
  width?: number;
}

export interface MapViewProps {
  network: NetworkCollection | null;
  aircraft?: readonly LiveAircraft[];
  /** Corridor level by `edgeKey(from, to)`; corridors missing from the map are drawn grey. */
  corridorLevels?: ReadonlyMap<string, TrafficLevel>;
  routes?: readonly MapRoute[];
  selectedAircraftId?: string | null;
  onSelectAircraft?: (id: string | null) => void;
  /** Called once the style has loaded; `hasBasemap` is false on the plain-background fallback. */
  onReady?: (info: { hasBasemap: boolean }) => void;
  /** Basemap flavor, read once when the map is created (remount to change it). Default `light`. */
  flavor?: MapFlavor;
  /** Called with the map once it is ready (and with null when it is removed). */
  onMap?: (map: MlMap | null) => void;
  className?: string;
  ariaLabel?: string;
}

const EMPTY: GeoJSON.FeatureCollection = { type: "FeatureCollection", features: [] };
let protocolRegistered = false;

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

export function MapView({ network, aircraft = [], corridorLevels, routes = [], selectedAircraftId = null, onSelectAircraft, onReady, flavor = "light", onMap, className, ariaLabel = "Map" }: MapViewProps) {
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
    let cancelled = false;
    let created: MlMap | null = null;
    (async () => {
      if (!protocolRegistered) {
        maplibregl.setWorkerUrl(workerUrl);
        maplibregl.addProtocol("pmtiles", new Protocol().tile);
        protocolRegistered = true;
      }
      const hasBasemap = await basemapAvailable();
      if (cancelled) return;
      const m = new maplibregl.Map({
        container: el,
        style: basemapStyle(hasBasemap, flavor),
        bounds: FOCUS_BOUNDS,
        fitBoundsOptions: { padding: 24 },
        attributionControl: false,
        canvasContextAttributes: { antialias: true },
      });
      created = m;
      (window as unknown as { __map?: MlMap }).__map = m;
      await new Promise<void>((res) => (m.loaded() ? res() : m.once("load", () => res())));
      if (cancelled) return;
      for (const status of Object.keys(AIRCRAFT_COLOR) as (keyof typeof AIRCRAFT_COLOR)[]) m.addImage(`plane-${status}`, planeImage(AIRCRAFT_COLOR[status]), { pixelRatio: 2 });
      for (const id of ["corridors", "routes", "sites", "waypoints", "aircraft"]) m.addSource(id, { type: "geojson", data: EMPTY });
      m.addLayer({ id: "corridor-casing", type: "line", source: "corridors", filter: ["==", ["get", "kind"], "corridor"], paint: { "line-color": "#ffffff", "line-width": 9, "line-opacity": 0.85 } });
      m.addLayer({
        id: "corridor-line",
        type: "line",
        source: "corridors",
        filter: ["==", ["get", "kind"], "corridor"],
        layout: { "line-cap": "round", "line-join": "round" },
        paint: { "line-color": ["match", ["get", "level"], "low", TRAFFIC_COLOR.low, "moderate", TRAFFIC_COLOR.moderate, "heavy", TRAFFIC_COLOR.heavy, NO_DATA_COLOR], "line-width": 5 },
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
      cancelled = true;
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
      features: routes.map((r) => ({ type: "Feature", geometry: { type: "LineString", coordinates: r.coordinates }, properties: { id: r.id, color: r.color, width: r.width ?? 5 } })),
    });
  }, [map, routes]);

  return <div ref={container} className={`map ${className ?? ""}`} role="region" aria-label={ariaLabel} data-testid="map" data-ready={map ? "1" : "0"} data-flavor={flavor} />;
}
