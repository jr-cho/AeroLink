/** Side-panel cards of the Ops dashboard. */
import { X } from "lucide-react";
import { useCallback, useEffect, useMemo, useState, type ReactNode } from "react";
import { api } from "../api/client.ts";
import { isEval } from "../api/guards.ts";
import type { AccuracyBody, EvalBody, Flight, LiveAircraft, LiveSnapshot, ScenarioList, TrafficLevel } from "../api/types.ts";
import { TRAFFIC_COLOR, TRAFFIC_LABEL } from "../shared/colors.ts";
import { hotspots, type AttentionItem, type BoardRow, type Horizon } from "./attention.ts";
import { fmtClock, fmtDuration, fmtFt, fmtKt, fmtPct } from "../shared/format.ts";

export type { Horizon };
export const HORIZONS: { key: Horizon; label: string }[] = [
  { key: "now", label: "Now" },
  { key: "in_15_min", label: "+15 min" },
  { key: "in_30_min", label: "+30 min" },
];

export function Card({ title, children, testId }: { title: string; children: ReactNode; testId?: string }) {
  return (
    <section className="card" data-testid={testId} aria-label={title}>
      <h2>{title}</h2>
      {children}
    </section>
  );
}

/** "From A via B, C to D" (two nodes: "From A to D"). */
function routeText(names: string[]): string {
  if (names.length < 2) return `From ${names[0] ?? ""}`;
  const mid = names.slice(1, -1);
  return `From ${names[0]}${mid.length ? ` via ${mid.join(", ")}` : ""} to ${names[names.length - 1]}`;
}

function LevelChip({ level }: { level: TrafficLevel }) {
  return (
    <span className="chip">
      <span className="chip-dot" style={{ background: TRAFFIC_COLOR[level] }} />
      {TRAFFIC_LABEL[level]}
    </span>
  );
}

// -------------------------------------------------------------------------------------------------------------
export function AttentionPanel({ items, onSelect }: { items: AttentionItem[]; onSelect: (aircraftId: string) => void }) {
  return (
    <Card title={`Needs attention (${items.length})`} testId="attention-panel">
      {items.length === 0 ? (
        <p className="muted" data-testid="attention-empty">
          Nothing needs attention
        </p>
      ) : (
        <ul className="attention" data-testid="attention-list">
          {items.map((i) => (
            <li key={i.key} data-testid="attention-item" data-kind={i.kind}>
              {i.aircraftId ? (
                <button type="button" className="attention-btn" onClick={() => onSelect(i.aircraftId!)}>
                  {i.text}
                </button>
              ) : (
                <span>{i.text}</span>
              )}
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}

// -------------------------------------------------------------------------------------------------------------
export function HotspotsPanel({ snapshot, names, horizon, onHorizon }: { snapshot: LiveSnapshot | null; names: ReadonlyMap<string, string>; horizon: Horizon; onHorizon: (h: Horizon) => void }) {
  const groups = useMemo(() => hotspots(snapshot), [snapshot]);
  const label = (id: string) => names.get(id) ?? id;
  return (
    <Card title="Congestion hotspots" testId="traffic-panel">
      <div className="segmented" role="group" aria-label="Forecast horizon">
        {HORIZONS.map((h) => (
          <button key={h.key} type="button" aria-pressed={horizon === h.key} data-horizon={h.key} onClick={() => onHorizon(h.key)}>
            {h.label}
          </button>
        ))}
      </div>
      <ul className="legend" aria-label="Legend">
        {(Object.keys(TRAFFIC_COLOR) as TrafficLevel[]).map((l) => (
          <li key={l}>
            <span className="chip-dot" style={{ background: TRAFFIC_COLOR[l] }} /> {TRAFFIC_LABEL[l]}
          </li>
        ))}
      </ul>
      {HORIZONS.map((h) => {
        const rows = groups[h.key];
        return (
          <div key={h.key} data-testid={`hotspots-${h.key}`}>
            <h3>{h.label}</h3>
            {rows.length === 0 ? (
              <p className="muted">No heavy or moderate corridors</p>
            ) : (
              <ul className="busiest" data-testid="hotspots">
                {rows.slice(0, 6).map((e) => (
                  <li key={e.edge} data-testid="hotspot">
                    <span className="edge-name">
                      {label(e.from)} to {label(e.to)}
                    </span>
                    <span className="edge-levels">
                      <LevelChip level={e.level} />
                      {` · ${e.flights} ${e.flights === 1 ? "flight" : "flights"}`}
                    </span>
                  </li>
                ))}
              </ul>
            )}
          </div>
        );
      })}
    </Card>
  );
}

// -------------------------------------------------------------------------------------------------------------
export function FlightsBoard({ rows, onSelect }: { rows: BoardRow[]; onSelect: (aircraftId: string) => void }) {
  return (
    <section className="board" aria-label="Flights board" data-testid="flights-board">
      <h2>Flights board</h2>
      {rows.length === 0 ? (
        <p className="muted" data-testid="board-empty">
          No active flights
        </p>
      ) : (
        <div className="board-scroll">
          <table className="table board-table">
            <thead>
              <tr>
                <th>Callsign</th>
                <th>Route</th>
                <th>Status</th>
                <th>AI-predicted arrival</th>
                <th>Live ETA</th>
                <th>Late</th>
                <th>Congestion ahead</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => (
                <tr key={r.id} data-testid="board-row">
                  <td data-label="Callsign">
                    <button type="button" className="attention-btn" onClick={() => onSelect(r.aircraftId)}>
                      <strong>{r.callsign}</strong>
                    </button>
                  </td>
                  <td data-label="Route" data-testid="board-route">
                    {r.origin} to {r.destination}
                  </td>
                  <td data-label="Status" data-testid="board-status">
                    {r.status}
                  </td>
                  <td data-label="AI-predicted arrival" data-testid="board-predicted">
                    {fmtClock(r.predicted)} <span className="muted">(likely {fmtClock(r.p10)} to {fmtClock(r.p90)})</span>
                  </td>
                  <td data-label="Live ETA" data-testid="board-live">
                    {r.liveEta ? fmtClock(r.liveEta) : "n/a"}
                  </td>
                  <td data-label="Late" data-testid="board-late">
                    {r.liveEta === null ? "n/a" : r.late === null ? "On time" : <strong>+{r.late} min</strong>}
                  </td>
                  <td data-label="Congestion ahead" data-testid="board-congestion">
                    {r.worst ? <LevelChip level={r.worst} /> : "n/a"}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

// -------------------------------------------------------------------------------------------------------------
export function ScenarioPanel({ snapshot }: { snapshot: LiveSnapshot | null }) {
  const [list, setList] = useState<ScenarioList | null>(null);
  const [choice, setChoice] = useState("");
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);

  useEffect(() => {
    void api.scenarios().then((r) => {
      if (r.ok) {
        setList(r.data);
        setChoice((c) => c || r.data.current);
      }
    });
  }, []);

  const current = snapshot?.sim.scenario ?? list?.current ?? "unknown";
  const state = snapshot?.sim.state ?? list?.state ?? "unknown";

  const apply = useCallback(
    async (name: string, what: string) => {
      setBusy(true);
      setMsg(null);
      const r = await api.setScenario(name);
      setBusy(false);
      setMsg(r.ok ? { ok: true, text: `${what} ${name}.` } : { ok: false, text: `Could not change the scenario: ${r.error}` });
    },
    [],
  );

  return (
    <Card title="Simulation scenario" testId="scenario-panel">
      <p className="kv">
        <span>Current</span>
        <strong data-testid="scenario-current">{current}</strong>
      </p>
      <p className="kv">
        <span>State</span>
        <strong data-testid="scenario-state">{state}</strong>
      </p>
      {list ? (
        <div className="row">
          <select aria-label="Scenario" value={choice} onChange={(e) => setChoice(e.target.value)}>
            {list.scenarios.map((s) => (
              <option key={s.name} value={s.name}>
                {s.name}
              </option>
            ))}
          </select>
          <button type="button" className="btn" disabled={busy || !choice} onClick={() => void apply(choice, "Switched to")}>
            Switch
          </button>
          <button type="button" className="btn" disabled={busy || current === "unknown"} onClick={() => void apply(current, "Restarted")}>
            Restart
          </button>
        </div>
      ) : (
        <p className="muted">Scenario list unavailable.</p>
      )}
      {msg && (
        <p className={msg.ok ? "note-ok" : "form-error"} role="status">
          {msg.text}
        </p>
      )}
    </Card>
  );
}

// -------------------------------------------------------------------------------------------------------------
const sec = (s: number) => `${Math.round(s)} s`;

/** Weighted mean over scenarios, skipping the ones without a value (B0 has no ETA). */
function wmean(items: { v: number | null | undefined; w: number }[]): number | null {
  const used = items.filter((i): i is { v: number; w: number } => typeof i.v === "number" && i.w > 0);
  const w = used.reduce((a, i) => a + i.w, 0);
  return w === 0 ? null : used.reduce((a, i) => a + i.v * i.w, 0) / w;
}

/** The B0 vs AI headline over all scenarios (trip-weighted door-to-door, flight-weighted ETA, summed recommendations). */
export function evalHeadline(ev: EvalBody) {
  const side = (k: "B0" | "AI") => ({
    door: wmean(ev.scenarios.map((s) => ({ v: s.configs[k].route_travel_time.door_to_door_mean_s, w: s.configs[k].trips }))),
    etaErr: wmean(ev.scenarios.map((s) => ({ v: s.configs[k].eta?.mae_s, w: s.configs[k].eta?.flights ?? 0 }))),
    coverage: wmean(ev.scenarios.map((s) => ({ v: s.configs[k].eta?.coverage_p10_p90, w: s.configs[k].eta?.flights ?? 0 }))),
  });
  let requests = 0;
  let differs = 0;
  for (const s of ev.scenarios) {
    requests += s.configs.AI.recommendation_frequency?.requests ?? 0;
    differs += s.configs.AI.recommendation_frequency?.differs_from_shortest ?? 0;
  }
  return {
    trips: ev.scenarios.reduce((a, s) => a + s.configs.AI.trips, 0),
    b0: side("B0"),
    ai: side("AI"),
    requests,
    differs,
  };
}

const secOrNa = (x: number | null | undefined) => (typeof x === "number" ? sec(x) : "n/a");
const pctOrNa = (x: number | null | undefined) => (typeof x === "number" ? fmtPct(x) : "n/a");
const signed = (x: number) => `${x >= 0 ? "+" : "-"}${Math.abs(x).toFixed(1)} s`;

/** Zero intrinsic width: a wide table scrolls inside its box instead of widening the page at phone widths. */

function EvalResults({ ev }: { ev: EvalBody }) {
  const h = evalHeadline(ev);
  const demo = ev.demo;
  const rows: [string, string, string][] = [
    ["Door-to-door, mean", secOrNa(h.b0.door), secOrNa(h.ai.door)],
    ["ETA error, mean", "n/a", secOrNa(h.ai.etaErr)],
    ["ETA inside p10-p90", "n/a", pctOrNa(h.ai.coverage)],
    ["Recommendation differs from shortest", "n/a", h.requests === 0 ? "n/a" : `${h.differs} of ${h.requests} (${fmtPct(h.differs / h.requests)})`],
  ];
  const sm = ev.summary;
  return (
    <>
      <p className="muted" data-testid="eval-meta">
        {ev.synthetic && <strong>SYNTHETIC </strong>}
        simulated traffic, {sm.scenarios} scenarios, {h.trips} trips. AI better in {sm.ai_better}, equal in {sm.equal}, worse in {sm.ai_worse}.
      </p>
      <div className="table-scroll">
        <table className="table" data-testid="eval-table">
          <thead>
            <tr>
              <th>All scenarios</th>
              <th>B0</th>
              <th>AI</th>
            </tr>
          </thead>
          <tbody>
            {rows.map(([k, a, b]) => (
              <tr key={k}>
                <td>{k}</td>
                <td>{a}</td>
                <td>{b}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {demo.window_s === null ? (
        <p data-testid="eval-demo-nowin" role="note">
          <strong>No AI route advantage on the demo ({demo.origin} to {demo.destination}).</strong>{" "}
          {(demo.reason ?? "The AI never recommended a route different from shortest path").replace(/[.\s]+$/, "")}. The AI agrees with shortest path everywhere, so there is no departure window in which its route is faster.
        </p>
      ) : (
        <p data-testid="eval-demo-window">
          Demo ({demo.origin} to {demo.destination}): the AI route beats shortest path in a departure window of {fmtDuration(demo.window_s)}.
        </p>
      )}
      <h3>Per scenario</h3>
      <div className="table-scroll">
        <table className="table" data-testid="eval-scenarios">
          <thead>
            <tr>
              <th>Scenario</th>
              <th>Trips</th>
              <th>B0 mean</th>
              <th>AI mean</th>
              <th>AI minus B0</th>
              <th>ETA error</th>
              <th>ETA coverage</th>
              <th>AI differs</th>
            </tr>
          </thead>
          <tbody>
            {ev.scenarios.map((s) => {
              const ai = s.configs.AI;
              const rf = ai.recommendation_frequency;
              return (
                <tr key={s.scenario} data-testid={`eval-row-${s.scenario}`}>
                  <td>
                    {s.scenario}
                    {ev.synthetic && s.synthetic_slowdown && <strong data-testid="eval-synthetic"> SYNTHETIC</strong>}
                  </td>
                  <td>{ai.trips}</td>
                  <td>{secOrNa(s.configs.B0.route_travel_time.door_to_door_mean_s)}</td>
                  <td>{secOrNa(ai.route_travel_time.door_to_door_mean_s)}</td>
                  <td>{signed(s.delta_ai_minus_b0.door_to_door_mean_s)}</td>
                  <td>{secOrNa(ai.eta?.mae_s)}</td>
                  <td>{pctOrNa(ai.eta?.coverage_p10_p90)}</td>
                  <td>{rf ? `${rf.differs_from_shortest}/${rf.requests}` : "n/a"}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </>
  );
}

export function AccuracyPanel() {
  const [acc, setAcc] = useState<AccuracyBody | null | undefined>(undefined);
  const [ev, setEv] = useState<EvalBody | null | undefined>(undefined);

  useEffect(() => {
    let stop = false;
    const loadAcc = () =>
      void api.accuracy().then((r) => {
        if (!stop) setAcc(r.ok ? r.data : null);
      });
    loadAcc();
    const t = window.setInterval(loadAcc, 30_000);
    void api.evalResults().then((r) => {
      if (!stop) setEv(r.ok && isEval(r.data) ? r.data : null);
    });
    return () => {
      stop = true;
      window.clearInterval(t);
    };
  }, []);

  return (
    <>
      <Card title="AI prediction vs actual" testId="accuracy-panel">
      {acc === undefined ? (
        <p className="muted">Loading…</p>
      ) : acc === null || acc.n_flights === 0 ? (
        <p className="muted">No landed flights yet.</p>
      ) : (
        <dl className="stats" data-testid="accuracy-live">
          <div>
            <dt>Flights</dt>
            <dd>{acc.n_flights}</dd>
          </div>
          <div>
            <dt>ETA error, mean</dt>
            <dd>{acc.eta_mae_s === null ? "n/a" : sec(acc.eta_mae_s)}</dd>
          </div>
          <div>
            <dt>Inside p10-p90</dt>
            <dd>{acc.coverage === null ? "n/a" : fmtPct(acc.coverage)}</dd>
          </div>
        </dl>
      )}
      </Card>
      <Card title="Results: shortest path vs AI" testId="eval-panel">
        {ev === undefined ? (
          <p className="muted">Loading…</p>
        ) : ev === null ? (
          <p className="muted">No evaluation results available.</p>
        ) : (
          <EvalResults ev={ev} />
        )}
      </Card>
    </>
  );
}

// -------------------------------------------------------------------------------------------------------------
export function FlightResults({ snapshot }: { snapshot: LiveSnapshot | null }) {
  const [dismissed, setDismissed] = useState<ReadonlySet<string>>(new Set());
  const results = (snapshot?.flight_results ?? []).filter((f): f is Flight & { result: NonNullable<Flight["result"]> } => f.result !== null && !dismissed.has(f.flight_id));
  if (results.length === 0) return null;
  const callsign = (id: string) => snapshot?.aircraft.find((a) => a.id === id)?.callsign ?? id;
  return (
    <Card title="Flight results" testId="flight-results">
      <ul className="results">
        {results.slice(-3).reverse().map((f) => {
          const { chosen, alternative, difference_s } = f.result;
          const err = (new Date(chosen.actual_arrival).getTime() - new Date(chosen.predicted_arrival).getTime()) / 1000;
          return (
            <li key={f.flight_id} data-testid="flight-result">
              <button type="button" className="icon-btn" aria-label="Dismiss" onClick={() => setDismissed((s) => new Set(s).add(f.flight_id))}>
                <X size={14} aria-hidden="true" />
              </button>
              <strong>{callsign(f.aircraft_id)}</strong> landed {fmtClock(chosen.actual_arrival)}
              <br />
              Actual {fmtClock(chosen.actual_arrival)} vs predicted {fmtClock(chosen.predicted_arrival)} ({err >= 0 ? "+" : "-"}
              {fmtDuration(Math.abs(err))})
              <br />
              <span className="muted">
                {alternative && difference_s !== null
                  ? `simulated alternative (${alternative.role.replace("_", "-")}): ${Math.round(alternative.travel_time_s)} s; chosen route ${difference_s >= 0 ? `${Math.round(difference_s)} s faster` : `${Math.round(-difference_s)} s slower`}`
                  : `no simulated alternative: ${f.result.alternative_reason ?? "none was available"}`}
              </span>
            </li>
          );
        })}
      </ul>
    </Card>
  );
}

// -------------------------------------------------------------------------------------------------------------
export function AircraftPopover({ aircraft, snapshot, names, onClose }: { aircraft: LiveAircraft; snapshot: LiveSnapshot; names: ReadonlyMap<string, string>; onClose: () => void }) {
  const flight = snapshot.flights.find((f) => f.aircraft_id === aircraft.id);
  const label = (id: string) => names.get(id) ?? id;
  return (
    <div className="popover" role="dialog" aria-label={`Aircraft ${aircraft.callsign}`} data-testid="aircraft-popover">
      <button type="button" className="icon-btn" aria-label="Close" onClick={onClose}>
        <X size={14} aria-hidden="true" />
      </button>
      <h3>
        {aircraft.callsign} <span className="muted">{aircraft.id}</span>
      </h3>
      <dl className="stats compact">
        <div>
          <dt>Speed</dt>
          <dd>{fmtKt(aircraft.ground_speed_mps)}</dd>
        </div>
        <div>
          <dt>Heading</dt>
          <dd>{Math.round(aircraft.heading_deg)}°</dd>
        </div>
        <div>
          <dt>Altitude</dt>
          <dd>{fmtFt(aircraft.alt_m)}</dd>
        </div>
      </dl>
      <p className="muted">Status: {aircraft.status}</p>
      {aircraft.status === "paired" && <span className="chip paired">Paired</span>}
      {flight && (
        <p>
          {routeText(flight.path.map(label))}
          <br />
          ETA {fmtClock(flight.predicted_eta)}
        </p>
      )}
    </div>
  );
}
