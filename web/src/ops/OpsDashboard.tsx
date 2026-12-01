import { useEffect, useMemo, useState } from "react";
import { api } from "../api/client.ts";
import type { NetworkCollection } from "../api/types.ts";
import { useLive } from "../live/LiveProvider.tsx";
import { MapView } from "../map/MapView.tsx";
import { corridorLevels, indexNetwork } from "../map/network.ts";
import { attentionItems, boardRows, nodeCoords } from "./attention.ts";
import { AircraftPopover, AttentionPanel, FlightsBoard, HotspotsPanel, type Horizon } from "./panels.tsx";

/** `demo_flight_failures` from `GET /readyz`, polled; 0 while unknown. */
function useDemoFailures(everyMs = 15_000): number {
  const [n, setN] = useState(0);
  useEffect(() => {
    let stop = false;
    const load = async () => {
      const r = await api.readyz();
      if (!stop) setN(r.ok && r.data && typeof r.data.demo_flight_failures === "number" ? r.data.demo_flight_failures : 0);
    };
    void load();
    const t = window.setInterval(() => void load(), everyMs);
    return () => {
      stop = true;
      window.clearInterval(t);
    };
  }, [everyMs]);
  return n;
}

export function OpsDashboard() {
  const { snapshot, connection } = useLive();
  const [network, setNetwork] = useState<NetworkCollection | null>(null);
  const [horizon, setHorizon] = useState<Horizon>("now");
  const [selected, setSelected] = useState<string | null>(null);
  const failures = useDemoFailures();

  useEffect(() => {
    void api.network().then((r) => r.ok && setNetwork(r.data));
  }, []);

  const names = useMemo(() => indexNetwork(network).names, [network]);
  const coords = useMemo(() => nodeCoords(network), [network]);
  const levels = useMemo(() => corridorLevels(snapshot?.traffic.edges ?? [], horizon), [snapshot, horizon]);
  const items = useMemo(() => attentionItems(snapshot, names, coords, failures), [snapshot, names, coords, failures]);
  const rows = useMemo(() => boardRows(snapshot, names, coords), [snapshot, names, coords]);
  const aircraft = snapshot?.aircraft ?? [];
  const sel = selected ? aircraft.find((a) => a.id === selected) : undefined;

  return (
    <div className="ops-layout">
      <div className="ops-main">
        <div className="map-wrap">
          <MapView network={network} aircraft={aircraft} corridorLevels={levels} selectedAircraftId={selected} onSelectAircraft={setSelected} ariaLabel="Live airspace map" />
          <div className="map-badge" data-testid="aircraft-count">
            {aircraft.length} aircraft{horizon !== "now" ? ` · predicted ${horizon === "in_15_min" ? "+15" : "+30"} min` : ""}
          </div>
          {connection !== "live" && snapshot && <div className="map-stale">Data may be out of date ({connection})</div>}
          {sel && snapshot && <AircraftPopover aircraft={sel} snapshot={snapshot} names={names} onClose={() => setSelected(null)} />}
        </div>
        <FlightsBoard rows={rows} onSelect={setSelected} />
      </div>
      <aside className="side-panel" aria-label="Monitoring panels">
        <AttentionPanel items={items} onSelect={setSelected} />
        <HotspotsPanel snapshot={snapshot} names={names} horizon={horizon} onHorizon={setHorizon} />
      </aside>
    </div>
  );
}
