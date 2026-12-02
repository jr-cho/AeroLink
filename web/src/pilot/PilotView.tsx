/** `/pilot`: the AeroLink-Pilot screen for the aircraft this screen is paired with (D16, PLAN M6). A full-bleed map with floating cards. */
import { Minus, Navigation, Plus, Settings, Sparkles } from "lucide-react";
import type { Map as MlMap } from "maplibre-gl";
import * as maplibregl from "maplibre-gl";
import { createPortal } from "react-dom";
import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { api } from "../api/client.ts";
import type { Flight, LiveAircraft, NetworkCollection, PilotMe, PilotSnapshot, TrafficEdge } from "../api/types.ts";
import { DisclaimerModal } from "../disclaimer/DisclaimerModal.tsx";
import { useDisclaimer } from "../disclaimer/DisclaimerProvider.tsx";
import { AppShell } from "../layout/AppShell.tsx";
import { MapView, setPuckSize, type MapRoute } from "../map/MapView.tsx";
import { corridorLevels, indexNetwork } from "../map/network.ts";
import { navigate } from "../router.tsx";
import { FlightPanel } from "./FlightPanel.tsx";
import { buildGuide, cardinalShort, corridorHighways } from "./guidance.ts";
import { currentSite, destinationSites, edgeGeometry, favoriteSites, HORIZON_FIELD, inFlightHorizon, loadHorizon, nodeCoords, optionLines, pathLine, saveHorizon, type Horizon } from "./helpers.ts";
import { puckDiameter } from "./puckSize.ts";
import { useNight } from "./night.ts";
import { PlanPanel, type Plan } from "./PlanPanel.tsx";
import { RerouteOffer } from "./RerouteOffer.tsx";
import { Shield } from "./Shield.tsx";
import { AiSheet, SettingsSheet } from "./Sheets.tsx";
import { usePilotSocket } from "./usePilotSocket.ts";
import "./pilot.css";

const NO_MAP_ROUTES: MapRoute[] = [];
const NO_EDGES: TrafficEdge[] = [];
const HORIZON_REFRESH_MS = 60_000;
const GUIDE_PITCH = 55;
const GUIDE_ZOOM = 11.5;
const NM_M = 1852;
const REFOLLOW_MS = 10_000;

/** An HTML marker on the map whose content is React. */
function MapMarker({ map, lngLat, anchor, offset, children, className }: { map: MlMap | null; lngLat: [number, number]; anchor: maplibregl.PositionAnchor; offset?: [number, number]; children: ReactNode; className: string }) {
  const el = useMemo(() => {
    const d = document.createElement("div");
    d.className = className;
    return d;
  }, [className]);
  const marker = useRef<maplibregl.Marker | null>(null);
  useEffect(() => {
    if (!map) return;
    const mk = new maplibregl.Marker({ element: el, anchor, offset, pitchAlignment: "viewport", rotationAlignment: "viewport" }).setLngLat(lngLat).addTo(map);
    marker.current = mk;
    return () => {
      mk.remove();
      marker.current = null;
    };
    // the position is updated below
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [map, el, anchor]);
  useEffect(() => {
    marker.current?.setLngLat(lngLat);
  }, [lngLat[0], lngLat[1]]); // eslint-disable-line react-hooks/exhaustive-deps
  return createPortal(children, el);
}

export function PilotView() {
  const [me, setMe] = useState<PilotMe | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [net, setNet] = useState<NetworkCollection | null>(null);
  const [snap, setSnap] = useState<PilotSnapshot | null>(null);
  const [plan, setPlan] = useState<Plan | null>(null);
  const [flight, setFlight] = useState<Flight | null>(null);
  const [leaving, setLeaving] = useState(false);
  const [sheet, setSheet] = useState<"settings" | "ai" | null>(null);
  const [tripOpen, setTripOpen] = useState(false);
  const [trafficEdges, setTrafficEdges] = useState<TrafficEdge[]>(NO_EDGES);
  /** How far ahead traffic is predicted (before a flight: the pilot's choice; remembered on this screen). */
  const [horizon, setHorizonState] = useState<Horizon>(loadHorizon);
  /** While flying the AI picks the horizon from the time left, recomputed at most once a minute. */
  const [flightHorizon, setFlightHorizon] = useState<Horizon>(15);
  const horizonCalc = useRef<{ flightId: string; at: number } | null>(null);
  const setHorizon = useCallback((h: Horizon) => {
    setHorizonState(h);
    saveHorizon(h);
  }, []);
  const [map, setMap] = useState<MlMap | null>(null);
  const [view, setView] = useState({ bearing: 0, pitch: 0, zoom: 9 });
  /** guidance: the pilot moved the map, so it stops following the aircraft until Re-center (or 10 s without touching it) */
  const [released, setReleased] = useState(false);
  /** The flight the pilot has finished with (ended, or its result card closed): snapshots that still carry it are ignored. */
  const dismissed = useRef<string | null>(null);
  /** Reroute offers the pilot has already answered on this screen (offer ids): the popup never comes back for them. */
  const [answered, setAnswered] = useState<readonly string[]>([]);
  const [rerouteNotice, setRerouteNotice] = useState<string | null>(null);
  const flightRef = useRef<Flight | null>(null);
  flightRef.current = flight;
  const home = useRef<string | null>(null);
  const { disclaimer } = useDisclaimer();
  const { night, mode, setMode } = useNight();
  const mapRef = useRef<MlMap | null>(null);
  const colRef = useRef<HTMLDivElement>(null);
  const probe = useRef<HTMLSpanElement>(null);
  const refollow = useRef<ReturnType<typeof setTimeout> | null>(null);

  // The page chrome outside the screen (the disclaimer strip) follows the night palette too.
  useEffect(() => {
    document.body.classList.toggle("pilot-night", night);
    return () => document.body.classList.remove("pilot-night");
  }, [night]);

  const sessionLost = useCallback(() => navigate("/?notice=expired", { replace: true }), []);

  const load = useCallback(async () => {
    setLoadError(null);
    const r = await api.pilotMe();
    if (!r.ok) {
      if (r.status === 401 || r.status === 403) navigate("/", { replace: true });
      else setLoadError(r.status === 0 ? "Can't reach AeroLink. Check your connection." : `Could not load your aircraft: ${r.error}`);
      return;
    }
    setMe(r.data);
    if (r.data.flight && r.data.flight.status !== "ended") setFlight(r.data.flight);
    const n = await api.network();
    if (n.ok) setNet(n.data);
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  // The predicted traffic per corridor (now, 15 and 30 min ahead), refreshed once a minute.
  useEffect(() => {
    if (!me) return;
    let stop = false;
    const pull = async () => {
      const t = await api.traffic();
      if (!stop && t.ok) setTrafficEdges(t.data.edges);
    };
    void pull();
    const id = setInterval(() => void pull(), 60_000);
    return () => {
      stop = true;
      clearInterval(id);
    };
  }, [me]);

  // The socket ends with 4401 when the session ended or the code was rotated: confirm with `pilot/me`, then leave.
  const recheck = useCallback(async () => {
    const r = await api.pilotMe();
    if (!r.ok && (r.status === 401 || r.status === 403)) sessionLost();
  }, [sessionLost]);

  const connection = usePilotSocket({ enabled: me !== null, onSnapshot: setSnap, onUnauthorized: () => void recheck() });

  // Follow the flight in each snapshot. A landed flight stays on screen (its result card) until the pilot closes it.
  useEffect(() => {
    if (!snap) return;
    const f = snap.flight;
    if (f) {
      if (f.flight_id === dismissed.current) return;
      if (f.status === "ended") setFlight((cur) => (cur?.flight_id === f.flight_id ? null : cur));
      else setFlight(f);
      return;
    }
    const cur = flightRef.current;
    if (cur && (cur.status === "flying" || cur.status === "planned")) {
      // The snapshot dropped the flight (it landed, or ended elsewhere): ask for its final state.
      void api.flight(cur.flight_id).then((r) => {
        if (!r.ok) return;
        if (r.data.status === "landed") setFlight(r.data);
        else if (r.data.status === "ended") setFlight((c) => (c?.flight_id === r.data.flight_id ? null : c));
      });
    }
  }, [snap]);

  const sites = useMemo(() => destinationSites(net), [net]);
  const names = useMemo(() => indexNetwork(net).names, [net]);
  const coords = useMemo(() => nodeCoords(net), [net]);
  const edges = useMemo(() => edgeGeometry(net), [net]);
  const highways = useMemo(() => corridorHighways(net), [net]);

  const aircraft: LiveAircraft | null = snap?.aircraft ?? me?.aircraft ?? null;
  const origin = currentSite(sites, aircraft);
  if (origin && !home.current) home.current = origin.id;

  const routes = useMemo<MapRoute[]>(() => {
    if (flight) {
      if (flight.status === "landed") return NO_MAP_ROUTES;
      return optionLines(flight.option, coords, { selected: true, segments: snap?.route_congestion.length ? snap.route_congestion : undefined, edges });
    }
    if (!plan) return NO_MAP_ROUTES;
    // Unselected options first so the selected one is drawn on top.
    const opts = [...plan.response.options].sort((a, b) => Number(a.option_id === plan.selectedId) - Number(b.option_id === plan.selectedId));
    return opts.flatMap((o) => optionLines(o, coords, { selected: o.option_id === plan.selectedId, edges }));
  }, [flight, plan, coords, edges, snap]);

  const mapAircraft = useMemo<LiveAircraft[]>(() => (aircraft ? [aircraft, ...(snap?.nearby ?? [])] : (snap?.nearby ?? [])), [aircraft, snap]);

  const guiding = flight !== null && flight.status !== "landed";

  // While flying: the horizon nearest the time left to the destination (live ETA, else the predicted one), at most once a minute.
  useEffect(() => {
    if (!guiding || !flight) {
      horizonCalc.current = null;
      return;
    }
    const last = horizonCalc.current;
    const now = Date.now();
    if (last && last.flightId === flight.flight_id && now - last.at < HORIZON_REFRESH_MS) return;
    horizonCalc.current = { flightId: flight.flight_id, at: now };
    const arrival = Date.parse(flight.live_eta ?? flight.predicted_eta);
    const left = (arrival - (snap ? Date.parse(snap.server_time) || now : now)) / 60_000;
    setFlightHorizon(Number.isFinite(left) ? inFlightHorizon(left) : 15);
  }, [guiding, flight, snap]);

  const levels = useMemo(() => corridorLevels(trafficEdges, HORIZON_FIELD[guiding ? flightHorizon : horizon]), [trafficEdges, guiding, flightHorizon, horizon]);
  const guide = useMemo(() => (guiding && flight && aircraft ? buildGuide(flight.option.path, coords, highways, names, aircraft) : null), [guiding, flight, aircraft, coords, highways, names]);
  const nowMs = snap ? Date.parse(snap.server_time) || Date.now() : Date.now();

  // The faster-route popup: only for the flight on screen, only while it flies, and once per offer.
  const snapOffer = snap?.reroute_offer ?? null;
  const offer = snapOffer && flight?.status === "flying" && snapOffer.flight_id === flight.flight_id && !answered.includes(snapOffer.offer_id) ? snapOffer : null;
  const offerId = offer?.offer_id;
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const offerLine = useMemo(() => (offer ? pathLine(offer.path.slice(Math.max(0, offer.path.indexOf(offer.switch_node))), coords, edges) : null), [offerId, coords, edges]);
  const answer = useCallback((id: string) => setAnswered((a) => (a.includes(id) ? a : [...a, id])), []);
  useEffect(() => {
    if (!rerouteNotice) return;
    const t = setTimeout(() => setRerouteNotice(null), 4000);
    return () => clearTimeout(t);
  }, [rerouteNotice]);
  // The offered route from the switch node onward (the part before it is the route already being flown), dashed, while the popup is open.
  useEffect(() => {
    if (!map || !offerLine || offerLine.length < 2) return;
    const data = { type: "Feature", properties: {}, geometry: { type: "LineString", coordinates: offerLine } } as const;
    map.addSource("reroute-offer", { type: "geojson", data });
    map.addLayer({ id: "reroute-offer-casing", type: "line", source: "reroute-offer", layout: { "line-cap": "round", "line-join": "round" }, paint: { "line-color": night ? "#1e1f20" : "#ffffff", "line-width": 11, "line-opacity": 0.9 } });
    map.addLayer({ id: "reroute-offer-line", type: "line", source: "reroute-offer", layout: { "line-cap": "butt", "line-join": "round" }, paint: { "line-color": night ? "#ffb020" : "#e8710a", "line-width": 6, "line-dasharray": [1.6, 1.4] } });
    return () => {
      try {
        if (map.getLayer("reroute-offer-line")) map.removeLayer("reroute-offer-line");
        if (map.getLayer("reroute-offer-casing")) map.removeLayer("reroute-offer-casing");
        if (map.getSource("reroute-offer")) map.removeSource("reroute-offer");
      } catch {
        // the map was removed first
      }
    };
  }, [map, offerLine, night]);

  /** The design unit in px: 1/1066 of the screen height in landscape, 1/1040 of its width in portrait (design spec 0). */
  const unit = useCallback(() => {
    const w = probe.current?.getBoundingClientRect().width ?? 0;
    return w > 0 ? w / 100 : 0.4;
  }, []);
  // The aircraft puck grows with the map zoom between 14 px (zoom 6 and out) and its design-unit size (about 50u, zoom 12 and in).
  useEffect(() => {
    if (!map) return;
    const size = () => setPuckSize(map, puckDiameter(map.getZoom(), Math.max(24, 50 * unit())) / 2);
    size();
    map.on("zoom", size);
    window.addEventListener("resize", size);
    return () => {
      map.off("zoom", size);
      window.removeEventListener("resize", size);
    };
  }, [map, unit]);

  const portrait = () => window.matchMedia("(orientation: portrait)").matches;

  /** Fit the aircraft, the Favorites sites and the drawn routes into the part of the map the cards leave free (spec 7.2). */
  const recenter = useCallback(() => {
    const m = mapRef.current;
    if (!m) return;
    const pts: [number, number][] = routes.flatMap((r) => r.coordinates);
    if (aircraft) pts.push([aircraft.lon, aircraft.lat]);
    if (!routes.length) for (const s of favoriteSites(sites, aircraft, home.current, origin?.id ?? null)) pts.push([s.lon, s.lat]);
    if (!pts.length) return;
    const u = unit();
    const col = colRef.current?.querySelector(".col")?.getBoundingClientRect();
    const padding = portrait()
      ? { top: 90 + 130 * u, left: 24, right: 24, bottom: (col ? col.height : 0) + 40 }
      : { top: 173 * u, bottom: 20, left: 140 * u + 20, right: 657 * u + 14 * u + 20 };
    const b = new maplibregl.LngLatBounds(pts[0]!, pts[0]!);
    for (const p of pts) b.extend(p);
    m.fitBounds(b, { padding, maxZoom: 11, duration: 600, pitch: 0, bearing: 0 });
  }, [routes, aircraft, sites, origin, unit]);

  // Browse and preview: fit when the map is ready and whenever the routes or the sites change.
  const fitKey = `${map ? 1 : 0}|${guiding ? "g" : flight ? "l" : "b"}|${plan?.request_id ?? ""}|${plan?.selectedId ? 1 : 0}|${sites.length}|${origin?.id ?? ""}`;
  useEffect(() => {
    if (!map || guiding || !sites.length) return;
    recenter();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [fitKey]);

  /** Guidance padding puts the aircraft right of the maneuver card, low on the screen (spec 7.2). */
  const guidePadding = useCallback(() => {
    const m = mapRef.current;
    const el = m?.getContainer();
    const W = el?.clientWidth ?? 800;
    const H = el?.clientHeight ?? 400;
    const u = unit();
    if (portrait()) return { top: 0.56 * H, left: 0, right: 0, bottom: 0 };
    const cardRight = 25 * u + 612 * u + 10;
    void W;
    return { top: 0.64 * H, left: cardRight, right: 0, bottom: 0 };
  }, [unit]);

  // Guidance: the camera follows the aircraft, heading up and pitched.
  const near = guide ? guide.progress.toNextM < 0.5 * NM_M : false;
  const lat = aircraft?.lat;
  const lon = aircraft?.lon;
  const heading = aircraft?.heading_deg ?? 0;
  const flightId = flight?.flight_id;
  useEffect(() => {
    if (!map || !guiding || released || lat === undefined || lon === undefined) return;
    map.easeTo({ center: [lon, lat], bearing: heading, pitch: GUIDE_PITCH, zoom: near ? GUIDE_ZOOM + 1 : GUIDE_ZOOM, padding: guidePadding(), duration: 800, easing: (t) => t });
  }, [map, guiding, released, lat, lon, heading, near, guidePadding]);
  useEffect(() => {
    setReleased(false);
    setTripOpen(false);
  }, [flightId]);
  // Back from guidance: north up, flat, fitted.
  const wasGuiding = useRef(false);
  useEffect(() => {
    if (wasGuiding.current && !guiding && map) {
      map.easeTo({ pitch: 0, bearing: 0, padding: { top: 0, left: 0, right: 0, bottom: 0 }, duration: 0 });
      recenter();
    }
    wasGuiding.current = guiding;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [guiding]);

  // Map events: camera state for the compass and 2D/3D, user moves release the follow, a tap closes the trip details.
  useEffect(() => {
    if (!map) return;
    const sync = () => setView({ bearing: map.getBearing(), pitch: map.getPitch(), zoom: map.getZoom() });
    const touched = (e: { originalEvent?: unknown }) => {
      if (!e.originalEvent || !flightRef.current || flightRef.current.status === "landed") return;
      setReleased(true);
      if (refollow.current) clearTimeout(refollow.current);
      refollow.current = setTimeout(() => setReleased(false), REFOLLOW_MS);
    };
    const tap = () => setTripOpen(false);
    map.on("move", sync);
    map.on("dragstart", touched);
    map.on("rotatestart", touched);
    map.on("pitchstart", touched);
    map.on("zoomstart", touched);
    map.on("click", tap);
    sync();
    return () => {
      map.off("move", sync);
      map.off("dragstart", touched);
      map.off("rotatestart", touched);
      map.off("pitchstart", touched);
      map.off("zoomstart", touched);
      map.off("click", tap);
      if (refollow.current) clearTimeout(refollow.current);
    };
  }, [map]);

  async function leave() {
    setLeaving(true);
    await api.pilotLogout();
    navigate("/", { replace: true });
  }

  async function acknowledge(version: string): Promise<{ ok: boolean; error?: string }> {
    const r = await api.pilotAck(version);
    if (!r.ok) {
      if (r.status === 401 || r.status === 403) {
        sessionLost();
        return { ok: true };
      }
      return { ok: false, error: r.status === 0 ? "Can't reach AeroLink. Try again." : `Could not record your acknowledgement: ${r.error}` };
    }
    setMe((m) => (m ? { ...m, disclaimer_ack_version: version } : m));
    return { ok: true };
  }

  if (!me) {
    return (
      <AppShell>
        <div className="pilot-center">
          {loadError ? (
            <div className="card pilot-error-card">
              <p className="form-error" role="alert">
                {loadError}
              </p>
              <button type="button" className="btn primary" onClick={() => void load()}>
                Try again
              </button>
            </div>
          ) : (
            <p className="muted" role="status">
              Loading your aircraft…
            </p>
          )}
        </div>
      </AppShell>
    );
  }

  const needAck = !disclaimer || me.disclaimer_ack_version !== disclaimer.version;
  const flavor = night ? "dark" : "light";
  const pitched = view.pitch > 1;
  const next = guide ? ([guide.progress.next.lon, guide.progress.next.lat] as [number, number]) : null;
  const showCallout = !!guide && guide.progress.toNextM > 0.2 * NM_M;

  return (
    <AppShell immersive>
      <div className={night ? "pilot night" : "pilot"} data-testid="pilot-screen" data-night={night ? "1" : "0"} data-guiding={guiding ? "1" : "0"}>
        {needAck && <DisclaimerModal side="pilot" onAcknowledge={acknowledge} />}
        <MapView key={flavor} flavor={flavor} look="pilot" network={net} aircraft={mapAircraft} corridorLevels={levels} routes={routes} selectedAircraftId={me.aircraft_id} ariaLabel="Pilot map" onMap={(m) => { mapRef.current = m; setMap(m); }} />
        <div className="pilot-ui">
          <span className="u-probe" ref={probe} aria-hidden="true" />

          {/* Settings, AI and (in guidance) the compass */}
          <div className="top-right">
            <button type="button" className="round-btn" onClick={() => setSheet(sheet === "settings" ? null : "settings")} aria-label="Settings" aria-expanded={sheet === "settings"} data-testid="settings-btn">
              <Settings aria-hidden="true" />
              {connection !== "live" && <i className={`conn-badge ${connection === "offline" ? "bad" : "warn"}`} aria-hidden="true" />}
            </button>
            <button type="button" className="round-btn" onClick={() => setSheet(sheet === "ai" ? null : "ai")} aria-label="AI" aria-expanded={sheet === "ai"} data-testid="ai-btn">
              <Sparkles aria-hidden="true" />
            </button>
            {guiding && (
              <div className="round-btn compass" role="img" aria-label={`Compass, ${cardinalShort(view.bearing)} is up`} data-testid="compass">
                {cardinalShort(view.bearing)}
              </div>
            )}
          </div>

          {/* Left control pills: not in guidance (the camera follows the aircraft) */}
          {!guiding && (
            <>
              <div className="pill-group pill-a">
                <button type="button" className="pill-cell" onClick={recenter} aria-label="Re-center map" data-testid="recenter">
                  <Navigation aria-hidden="true" />
                </button>
                <button type="button" className="pill-cell pill-text" onClick={() => map?.easeTo({ pitch: pitched ? 0 : GUIDE_PITCH, duration: 400 })} aria-label={pitched ? "Switch to 2D map" : "Switch to 3D map"} data-testid="pitch-toggle">
                  {pitched ? "2D" : "3D"}
                </button>
              </div>
              <div className="pill-group pill-b">
                <button type="button" className="pill-cell" onClick={() => map?.zoomIn({ duration: 250 })} aria-label="Zoom in" disabled={!map || view.zoom >= (map?.getMaxZoom() ?? 22) - 0.01}>
                  <Plus aria-hidden="true" />
                </button>
                <button type="button" className="pill-cell" onClick={() => map?.zoomOut({ duration: 250 })} aria-label="Zoom out" disabled={!map || view.zoom <= (map?.getMinZoom() ?? 0) + 0.01}>
                  <Minus aria-hidden="true" />
                </button>
              </div>
            </>
          )}

          {guiding && released && (
            <button type="button" className="round-btn recenter-fab" onClick={() => setReleased(false)} aria-label="Re-center map" data-testid="recenter">
              <Navigation aria-hidden="true" />
            </button>
          )}

          {guiding && guide?.roadName && (
            <div className="road-pill" data-testid="road-pill">
              {guide.roadName}
            </div>
          )}

          <div className="col-host" ref={colRef}>
            {flight ? (
              <FlightPanel
                key={flight.flight_id}
                flight={flight}
                kind={me.kind}
                names={names}
                congestion={snap?.route_congestion ?? []}
                guide={guide}
                nowMs={nowMs}
                expanded={tripOpen}
                onExpanded={setTripOpen}
                onEnded={(f) => {
                  dismissed.current = f.flight_id;
                  setFlight(null);
                }}
                onNewRequest={() => {
                  dismissed.current = flight.flight_id;
                  setFlight(null);
                }}
                onSessionLost={sessionLost}
              />
            ) : (
              <PlanPanel
                aircraftId={me.aircraft_id}
                origin={origin}
                position={aircraft}
                homeId={home.current}
                sites={sites}
                names={names}
                plan={plan}
                horizon={horizon}
                onOpenAi={() => setSheet("ai")}
                onPlan={setPlan}
                onSelect={(id) => setPlan((p) => (p ? { ...p, selectedId: id } : p))}
                onFlight={(f) => {
                  dismissed.current = null;
                  setFlight(f);
                }}
                onSessionLost={sessionLost}
              />
            )}
          </div>

          {offer && (
            <RerouteOffer
              key={offer.offer_id}
              offer={offer}
              onSwitched={(f) => {
                answer(offer.offer_id);
                setFlight(f);
              }}
              onClosed={(why) => {
                answer(offer.offer_id);
                if (why === "expired") setRerouteNotice("That route is no longer available.");
              }}
              onSessionLost={sessionLost}
            />
          )}
          {rerouteNotice && (
            <div className="reroute-notice" role="status" data-testid="reroute-notice">
              {rerouteNotice}
            </div>
          )}

          {sheet === "settings" && <SettingsSheet mode={mode} onMode={setMode} connection={connection} callsign={me.callsign} aircraftId={me.aircraft_id} leaving={leaving} onLeave={() => void leave()} onClose={() => setSheet(null)} />}
          {sheet === "ai" && <AiSheet horizon={horizon} onHorizon={setHorizon} flying={guiding} onClose={() => setSheet(null)} />}
        </div>

        {map && guiding && guide && next && (
          <>
            {guide.nextHighway && (
              <MapMarker map={map} lngLat={next} anchor="bottom" offset={[0, -6]} className="mk-shield">
                <Shield highway={guide.nextHighway} className="mk-shield-svg" />
              </MapMarker>
            )}
            {showCallout && (
              <MapMarker map={map} lngLat={next} anchor="top-left" offset={[2, 4]} className="mk-callout">
                <span className="callout" data-testid="callout">
                  {guide.area}
                </span>
              </MapMarker>
            )}
          </>
        )}
      </div>
    </AppShell>
  );
}
