/** The active flight as guidance (maneuver card + trip bar, expandable) and the landed result card. */
import { ArrowUp, ArrowUpLeft, ArrowUpRight, CheckCircle2, ChevronDown, ChevronRight, ChevronUp, CornerUpLeft, CornerUpRight, Loader2, PlaneLanding, Sparkles } from "lucide-react";
import { useState } from "react";
import { api } from "../api/client.ts";
import type { Flight, SegmentCongestion } from "../api/types.ts";
import { TRAFFIC_COLOR, TRAFFIC_LABEL } from "../shared/colors.ts";
import { fmtClock, fmtDuration } from "../shared/format.ts";
import { failureText, isSessionLost } from "./errors.ts";
import { fmtClockShort, fmtLegDistance, fmtTripNm, minutesUntil, type Guide, type Turn } from "./guidance.ts";
import { etaShift, flownLabel, resultSentences, siteName, worstLevel } from "./helpers.ts";
import { Shield } from "./Shield.tsx";

interface Props {
  flight: Flight;
  kind: "demo" | "unit";
  names: ReadonlyMap<string, string>;
  /** `route_congestion` from the pilot snapshot, when it has any. */
  congestion: readonly SegmentCongestion[];
  guide: Guide | null;
  /** "now" in ms: the snapshot's server time, else the clock */
  nowMs: number;
  expanded: boolean;
  onExpanded: (open: boolean) => void;
  onEnded: (f: Flight) => void;
  onNewRequest: () => void;
  onSessionLost: () => void;
}

const ARROW: Record<Turn | "arrive", typeof ArrowUp> = {
  straight: ArrowUp,
  "bear-left": ArrowUpLeft,
  "bear-right": ArrowUpRight,
  "turn-left": CornerUpLeft,
  "turn-right": CornerUpRight,
  arrive: PlaneLanding,
};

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
      <div className="r-scroll">
      <h2 id="result-title">
        <CheckCircle2 aria-hidden="true" /> Landed at {dest}
      </h2>
      {r ? (
        <>
          <dl className="kv-list">
            <div className="kv">
              <dt>Route flown</dt>
              <dd data-testid="result-flown">{flownLabel(r.chosen, r.alternative?.role)}</dd>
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
              <p className="r-text" data-testid="result-alternative">
                {s.alternative}
              </p>
              <p className="r-text" data-testid="result-difference">
                <strong>{s.difference}</strong>
              </p>
              <p className="muted small">The other route is a simulation, not something that happened.</p>
            </>
          )}
        </>
      ) : (
        <p className="muted">No comparison is available for this flight.</p>
      )}
      </div>
      <button type="button" className="go-btn" onClick={onNewRequest}>
        New request from {dest}
      </button>
    </section>
  );
}

export function FlightPanel({ flight, kind, names, congestion, guide, nowMs, expanded, onExpanded, onEnded, onNewRequest, onSessionLost }: Props) {
  const [confirming, setConfirming] = useState(false);
  const [legs, setLegs] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  if (flight.status === "landed") {
    return (
      <div className="col" data-view="landed">
        <ResultCard flight={flight} names={names} onNewRequest={onNewRequest} />
      </div>
    );
  }

  const dest = siteName(names, flight.option.path.at(-1) ?? "");
  const shift = etaShift(flight);
  const segments = congestion.length ? congestion : flight.option.segments;
  const demo = kind === "demo";
  const arrival = flight.live_eta ?? flight.predicted_eta;
  const level = worstLevel(segments);
  const Arrow = guide ? ARROW[guide.arrow] : ArrowUp;
  const dist = guide ? fmtLegDistance(guide.progress.toNextM) : null;
  const tripM = guide ? guide.progress.remainingM : flight.option.distance_m;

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
      {guide && dist && (
        <section className="maneuver" aria-label="Next maneuver" data-testid="maneuver">
          <div className="m-top">
            <Arrow className="m-arrow" aria-hidden="true" />
            <span className="m-word">{guide.word}</span>
          </div>
          <div className="m-dist" data-testid="maneuver-distance">
            {dist.value}
            {dist.unit && <span> {dist.unit}</span>}
          </div>
          {guide.nextHighway || guide.direction ? (
            <div className="m-road">
              {guide.nextHighway && <Shield highway={guide.nextHighway} className="m-shield" />}
              {guide.direction && <span>{guide.direction}</span>}
            </div>
          ) : null}
          <div className="m-area" data-testid="maneuver-area">
            {guide.area}
          </div>
        </section>
      )}

      <section className={`tripbar ${expanded ? "open" : ""}`} aria-labelledby="flight-title" data-testid="flight-panel">
        <h2 id="flight-title" className={expanded ? "trip-title" : "sr-only"}>
          {flight.status === "planned" ? "Flight planned to" : "Flying to"} {dest}
        </h2>
        {expanded && (
          <div className="trip-more">
            <div className="t-row t-likely">
              <span className="ai-mark">
                <Sparkles size={14} aria-hidden="true" /> AI
              </span>
              <span data-testid="trip-likely">
                <span className="t-dim">likely</span> {fmtClockShort(flight.option.eta.p10)} to {fmtClockShort(flight.option.eta.p90)}
              </span>
            </div>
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
                  <dd data-testid="eta-shift">{Math.round(shift / 60) === 0 ? "on the prediction" : shift > 0 ? `${fmtDuration(shift)} later` : `${fmtDuration(-shift)} earlier`}</dd>
                </div>
              )}
            </dl>
            <button type="button" className="t-row t-cong" aria-expanded={legs} onClick={() => setLegs((v) => !v)}>
              <span className="chip-dot" style={{ background: TRAFFIC_COLOR[level] }} aria-hidden="true" />
              <span>{TRAFFIC_LABEL[level]} congestion ahead</span>
              {legs ? <ChevronDown aria-hidden="true" /> : <ChevronRight aria-hidden="true" />}
            </button>
            {legs && <Segments segments={segments} names={names} />}
            {error && (
              <p className="form-error" role="alert" data-testid="flight-error">
                {error}
              </p>
            )}
            <button type="button" className="end-btn" onClick={() => (demo ? setConfirming(true) : void end())} disabled={busy}>
              End flight
            </button>
          </div>
        )}
        <div className="trip-row" aria-live="polite">
          <div className="t-col" data-testid="trip-arrival">
            <b>{fmtClockShort(arrival)}</b>
            <span>arrival</span>
          </div>
          <div className="t-col" data-testid="trip-minutes">
            <b>{minutesUntil(arrival, nowMs)}</b>
            <span>min</span>
          </div>
          <div className="t-col" data-testid="trip-distance">
            <b>{fmtTripNm(tripM)}</b>
            <span>NM</span>
          </div>
          <button type="button" className="t-chev" aria-expanded={expanded} aria-label={expanded ? "Hide trip details" : "Trip details"} onClick={() => onExpanded(!expanded)}>
            <span className="t-chev-disc">{expanded ? <ChevronDown aria-hidden="true" /> : <ChevronUp aria-hidden="true" />}</span>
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
                {busy ? (
                  <>
                    <Loader2 className="spin" size={16} aria-hidden="true" /> Ending…
                  </>
                ) : (
                  "Yes, end flight"
                )}
              </button>
            </div>
          </div>
        </div>
      )}
    </>
  );
}
