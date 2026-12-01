/** `/pilot`: the AeroLink-Pilot dashboard for the aircraft this screen is paired with (D16, PLAN M6). */
import { LocateFixed, LogOut, Moon, Sun } from "lucide-react";
import type { Map as MlMap } from "maplibre-gl";
import * as maplibregl from "maplibre-gl";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api } from "../api/client.ts";
import type { Flight, LiveAircraft, NetworkCollection, PilotMe, PilotSnapshot } from "../api/types.ts";
import { DisclaimerModal } from "../disclaimer/DisclaimerModal.tsx";
import { useDisclaimer } from "../disclaimer/DisclaimerProvider.tsx";
import { AppShell } from "../layout/AppShell.tsx";
import { MapView, type MapRoute } from "../map/MapView.tsx";
import { indexNetwork } from "../map/network.ts";
import { navigate } from "../router.tsx";
import { FlightPanel } from "./FlightPanel.tsx";
import { currentSite, destinationSites, nodeCoords, optionKind, OPTION_COLOR, optionLines } from "./helpers.ts";
import { PlanPanel, type Plan } from "./PlanPanel.tsx";
import { useNight } from "./night.ts";
import { usePilotSocket } from "./usePilotSocket.ts";
import "./pilot.css";

const CONNECTION_LABEL = { live: "Live", reconnecting: "Reconnecting…", offline: "Offline" } as const;
const NO_MAP_ROUTES: MapRoute[] = [];
const DOT_CLASS = { live: "", reconnecting: "warn", offline: "bad" } as const;
const LEGEND_LABEL = { recommended: "Recommended", shortest: "Shortest path", other: "Alternative" } as const;

export function PilotView() {
  const [me, setMe] = useState<PilotMe | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [net, setNet] = useState<NetworkCollection | null>(null);
  const [snap, setSnap] = useState<PilotSnapshot | null>(null);
  const [plan, setPlan] = useState<Plan | null>(null);
  const [flight, setFlight] = useState<Flight | null>(null);
  const [leaving, setLeaving] = useState(false);
  /** The flight the pilot has finished with (ended, or its result card closed): snapshots that still carry it are ignored. */
  const dismissed = useRef<string | null>(null);
  const flightRef = useRef<Flight | null>(null);
  flightRef.current = flight;
  const { disclaimer } = useDisclaimer();
  const { night, toggle: toggleNight } = useNight();
  const mapRef = useRef<MlMap | null>(null);
  const panelRef = useRef<HTMLDivElement>(null);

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

  const aircraft: LiveAircraft | null = snap?.aircraft ?? me?.aircraft ?? null;
  const origin = currentSite(sites, aircraft);

  const routes = useMemo<MapRoute[]>(() => {
    if (flight) {
      if (flight.status === "landed") return NO_MAP_ROUTES;
      return optionLines(flight.option, coords, { selected: true, segments: snap?.route_congestion.length ? snap.route_congestion : undefined });
    }
    if (!plan) return NO_MAP_ROUTES;
    // Unselected options first so the selected one is drawn on top.
    const opts = [...plan.response.options].sort((a, b) => Number(a.option_id === plan.selectedId) - Number(b.option_id === plan.selectedId));
    return opts.flatMap((o) => optionLines(o, coords, { selected: o.option_id === plan.selectedId }));
  }, [flight, plan, coords, snap]);

  const mapAircraft = useMemo<LiveAircraft[]>(() => (aircraft ? [aircraft, ...(snap?.nearby ?? [])] : (snap?.nearby ?? [])), [aircraft, snap]);

  /** Fit the aircraft and the drawn routes into the part of the map the panel leaves free. */
  function recenter() {
    const m = mapRef.current;
    if (!m) return;
    const pts: [number, number][] = routes.flatMap((r) => r.coordinates);
    if (aircraft) pts.push([aircraft.lon, aircraft.lat]);
    if (!pts.length) return;
    const portrait = window.matchMedia("(orientation: portrait)").matches;
    const panel = panelRef.current?.getBoundingClientRect();
    const padding = portrait
      ? { top: 90, left: 40, right: 40, bottom: (panel ? panel.height : 0) + 70 }
      : { top: 60, right: 90, bottom: 60, left: (panel ? panel.width : 0) + 60 };
    const b = new maplibregl.LngLatBounds(pts[0]!, pts[0]!);
    for (const p of pts) b.extend(p);
    m.fitBounds(b, { padding, maxZoom: 11, duration: 600 });
  }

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
  const legend = !flight && plan ? plan.response.options.map((o) => ({ id: o.option_id, kind: optionKind(o) })) : [];

  const flavor = night ? "dark" : "light";

  return (
    <AppShell immersive>
      <div className={night ? "pilot night" : "pilot"} data-testid="pilot-screen" data-night={night ? "1" : "0"}>
        {needAck && <DisclaimerModal side="pilot" onAcknowledge={acknowledge} />}
        <MapView key={flavor} flavor={flavor} network={net} aircraft={mapAircraft} routes={routes} selectedAircraftId={me.aircraft_id} ariaLabel="Pilot map" onMap={(m) => (mapRef.current = m)} />
        <div className="pilot-chip" data-testid="pilot-bar">
          <strong data-testid="pilot-callsign">{me.callsign}</strong>
          <span className="muted mono" data-testid="pilot-aircraft-id">
            {me.aircraft_id}
          </span>
          <button type="button" className="chip-btn" onClick={() => void leave()} disabled={leaving}>
            <LogOut size={16} aria-hidden="true" /> Leave aircraft
          </button>
        </div>
        <span className={`status-dot ${DOT_CLASS[connection]}`} role="status" aria-label={CONNECTION_LABEL[connection]} title={CONNECTION_LABEL[connection]} data-testid="connection" data-state={connection}>
          <i aria-hidden="true" />
        </span>
        <button type="button" className="round-map-btn night-toggle" onClick={toggleNight} aria-label={night ? "Switch to day map" : "Switch to night map"} aria-pressed={night} data-testid="night-toggle">
          {night ? <Sun size={22} aria-hidden="true" /> : <Moon size={22} aria-hidden="true" />}
        </button>
        <div className="panel-col" ref={panelRef}>
          <div className="map-tools">
            {legend.length > 0 && (
              <ul className="map-legend" aria-label="Route colours" data-testid="map-legend">
                {legend.map((l) => (
                  <li key={l.id}>
                    <span className="swatch" style={{ background: OPTION_COLOR[l.kind], height: l.kind === "recommended" ? 8 : 5 }} aria-hidden="true" />
                    {LEGEND_LABEL[l.kind]}
                  </li>
                ))}
              </ul>
            )}
            <button type="button" className="round-map-btn fab" onClick={recenter} aria-label="Re-center map" data-testid="recenter">
              <LocateFixed size={24} aria-hidden="true" />
            </button>
          </div>
          <div className="sheet pilot-panel" key={flight ? "flight" : "plan"}>
            {flight ? (
              <FlightPanel
                flight={flight}
                kind={me.kind}
                names={names}
                congestion={snap?.route_congestion ?? []}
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
                sites={sites}
                names={names}
                plan={plan}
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
        </div>
      </div>
    </AppShell>
  );
}
