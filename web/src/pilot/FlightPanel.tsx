/** The active flight (live ETA vs the ETA predicted at selection, congestion on the route) and the result card. */
import { CheckCircle2, PlaneTakeoff } from "lucide-react";
import { useState } from "react";
import { api } from "../api/client.ts";
import type { Flight, SegmentCongestion } from "../api/types.ts";
import { TRAFFIC_COLOR, TRAFFIC_LABEL } from "../shared/colors.ts";
import { fmtClock, fmtDuration } from "../shared/format.ts";
import { failureText, isSessionLost } from "./errors.ts";
import { etaShift, flownLabel, resultSentences, siteName } from "./helpers.ts";

interface Props {
  flight: Flight;
  kind: "demo" | "unit";
  names: ReadonlyMap<string, string>;
  /** `route_congestion` from the pilot snapshot, when it has any. */
  congestion: readonly SegmentCongestion[];
  onEnded: (f: Flight) => void;
  onNewRequest: () => void;
  onSessionLost: () => void;
}

function Segments({ segments, names }: { segments: readonly SegmentCongestion[]; names: ReadonlyMap<string, string> }) {
  return (
    <ul className="segments" data-testid="flight-segments">
      {segments.map((s) => (
        <li key={`${s.from}-${s.to}`}>
          <span className="chip-dot" style={{ background: TRAFFIC_COLOR[s.level] }} aria-hidden="true" />
          <span className="seg-name">
            {siteName(names, s.from)} to {siteName(names, s.to)}
          </span>
          <span className="muted">{TRAFFIC_LABEL[s.level]}</span>
        </li>
      ))}
    </ul>
  );
}

export function ResultCard({ flight, names, onNewRequest }: { flight: Flight; names: ReadonlyMap<string, string>; onNewRequest: () => void }) {
  const dest = siteName(names, flight.option.path.at(-1) ?? "");
  const r = flight.result;
  const s = r ? resultSentences(r) : null;
  return (
    <section className="card result-card" aria-labelledby="result-title" data-testid="result-card">
      <h2 id="result-title">
        <CheckCircle2 size={18} aria-hidden="true" /> Landed at {dest}
      </h2>
      {r ? (
        <>
          <dl className="kv-list">
            <div className="kv">
              <dt>Route flown</dt>
              <dd data-testid="result-flown">{flownLabel(r.chosen)}</dd>
            </div>
            <div className="kv">
              <dt>Predicted arrival</dt>
              <dd data-testid="result-predicted">{fmtClock(r.chosen.predicted_arrival)}</dd>
            </div>
            <div className="kv">
              <dt>Actual arrival</dt>
              <dd data-testid="result-actual">{fmtClock(r.chosen.actual_arrival)}</dd>
            </div>
            <div className="kv">
              <dt>Actual travel time</dt>
              <dd data-testid="result-time">{fmtDuration(r.chosen.travel_time_s)}</dd>
            </div>
          </dl>
          {!r.alternative && (
            <p className="muted" data-testid="result-no-alternative">
              No comparison: {r.alternative_reason ?? "no other route could be simulated"}.
            </p>
          )}
          {s && (
            <>
              <p data-testid="result-alternative">{s.alternative}</p>
              <p data-testid="result-difference">
                <strong>{s.difference}</strong>
              </p>
              <p className="muted small">The other route is a simulation, not something that happened.</p>
            </>
          )}
        </>
      ) : (
        <p className="muted">No comparison is available for this flight.</p>
      )}
      <button type="button" className="btn primary wide" onClick={onNewRequest}>
        New request from {dest}
      </button>
    </section>
  );
}

export function FlightPanel({ flight, kind, names, congestion, onEnded, onNewRequest, onSessionLost }: Props) {
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  if (flight.status === "landed") return <ResultCard flight={flight} names={names} onNewRequest={onNewRequest} />;

  const dest = siteName(names, flight.option.path.at(-1) ?? "");
  const shift = etaShift(flight);
  const segments = congestion.length ? congestion : flight.option.segments;
  const demo = kind === "demo";

  async function end() {
    setBusy(true);
    setError(null);
    const r = await api.endFlight(flight.flight_id);
    setBusy(false);
    if (!r.ok) {
      if (isSessionLost(r)) return onSessionLost();
      setConfirming(false);
      return setError(failureText(r, "end the flight"));
    }
    setConfirming(false);
    onEnded(r.data);
  }

  return (
    <>
      <section className="card" aria-labelledby="flight-title" data-testid="flight-panel">
        <h2 id="flight-title">
          <PlaneTakeoff size={18} aria-hidden="true" /> {flight.status === "planned" ? "Flight planned to" : "Flying to"} {dest}
        </h2>
        <dl className="kv-list">
          <div className="kv">
            <dt>ETA predicted at selection</dt>
            <dd data-testid="eta-predicted">{fmtClock(flight.predicted_eta)}</dd>
          </div>
          <div className="kv">
            <dt>Live ETA</dt>
            <dd data-testid="eta-live">{flight.live_eta ? fmtClock(flight.live_eta) : "not available yet"}</dd>
          </div>
          {shift !== null && (
            <div className="kv">
              <dt>Live vs predicted</dt>
              <dd data-testid="eta-shift">{shift === 0 ? "on the prediction" : shift > 0 ? `${fmtDuration(shift)} later` : `${fmtDuration(-shift)} earlier`}</dd>
            </div>
          )}
        </dl>
        <h3>Congestion on your route</h3>
        <Segments segments={segments} names={names} />
        {error && (
          <p className="form-error" role="alert" data-testid="flight-error">
            {error}
          </p>
        )}
        <div className="go-bar end-bar">
          <button type="button" className="btn danger wide" onClick={() => (demo ? setConfirming(true) : void end())} disabled={busy}>
            End flight
          </button>
        </div>
      </section>
      {confirming && (
        <div className="modal-backdrop" role="presentation">
          <div className="modal" role="alertdialog" aria-modal="true" aria-labelledby="end-title" data-testid="end-confirm">
            <h2 id="end-title">End this simulated flight?</h2>
            <p>The aircraft returns to its starting pad and no result is recorded.</p>
            <div className="modal-actions">
              <button type="button" className="btn" onClick={() => setConfirming(false)} disabled={busy}>
                Keep flying
              </button>
              <button type="button" className="btn danger" onClick={() => void end()} disabled={busy}>
                {busy ? "Ending…" : "Yes, end flight"}
              </button>
            </div>
          </div>
        </div>
      )}
    </>
  );
}
