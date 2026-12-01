/** Request routes to a destination, compare the ranked options, and pick one. */
import { Navigation, Search } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { api } from "../api/client.ts";
import type { Flight, RouteOption, RouteResponse } from "../api/types.ts";
import { TRAFFIC_COLOR, TRAFFIC_LABEL } from "../shared/colors.ts";
import { fmtClock, fmtDuration, fmtNm } from "../shared/format.ts";
import { failureText, isSessionLost } from "./errors.ts";
import { optionKind, OPTION_COLOR, siteName, uuid, worstLevel, type Site } from "./helpers.ts";

export interface Plan {
  request_id: string;
  response: RouteResponse;
  selectedId: string | null;
}

interface Props {
  aircraftId: string;
  origin: Site | null;
  sites: Site[];
  names: ReadonlyMap<string, string>;
  plan: Plan | null;
  onPlan: (p: Plan | null) => void;
  onSelect: (optionId: string) => void;
  onFlight: (f: Flight) => void;
  onSessionLost: () => void;
}

const BADGE_LABEL = { recommended: "Recommended", shortest: "Shortest path", other: "Alternative" } as const;

function Badges({ o }: { o: RouteOption }) {
  return (
    <span className="badges">
      {o.is_recommended && <span className="badge recommended">Recommended</span>}
      {o.is_shortest && <span className="badge shortest">Shortest path</span>}
    </span>
  );
}

function LevelDot({ level }: { level: keyof typeof TRAFFIC_COLOR }) {
  return <span className="chip-dot" style={{ background: TRAFFIC_COLOR[level] }} aria-hidden="true" />;
}

export function Compare({ recommended, shortest }: { recommended: RouteOption; shortest: RouteOption | undefined }) {
  const same = !shortest || shortest.option_id === recommended.option_id;
  const cols = same ? [recommended] : [recommended, shortest];
  const f2 = (x: number) => x.toFixed(2);
  const rows: [string, (o: RouteOption) => string][] = [
    ["Travel time T", (o) => fmtDuration(o.cost.travel_time_s)],
    ["Congestion penalty P (0 to 1)", (o) => f2(o.cost.congestion_penalty)],
    ["Weight λ (s per unit P)", (o) => `${Math.round(o.cost.lambda)}`],
    ["Total cost C = T + λ·P", (o) => `${Math.round(o.cost.total)} s`],
    ["ETA", (o) => fmtClock(o.eta.time)],
  ];
  return (
    <section className="card" aria-labelledby="compare-title" data-testid="compare">
      <h2 id="compare-title">Why this route</h2>
      {same ? (
        <p className="agree" data-testid="agree">
          AI agrees with shortest path
        </p>
      ) : null}
      <div className="table-scroll">
        <table className="table compare-table">
          <caption className="sr-only">Recommended route compared with the shortest path</caption>
          <thead>
            <tr>
              <th scope="col">Cost term</th>
              {cols.map((o, i) => (
                <th key={o.option_id} scope="col" data-testid={same ? "col-both" : i === 0 ? "col-recommended" : "col-shortest"}>
                  {same ? "Recommended and shortest" : i === 0 ? "Recommended (advisory)" : "Shortest path"}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.map(([label, f]) => (
              <tr key={label}>
                <th scope="row">{label}</th>
                {cols.map((o) => (
                  <td key={o.option_id}>{f(o)}</td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="explanation" data-testid="explanation">
        {recommended.explanation}
      </p>
    </section>
  );
}

export function PlanPanel({ aircraftId, origin, sites, names, plan, onPlan, onSelect, onFlight, onSessionLost }: Props) {
  const [dest, setDest] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  const [busy, setBusy] = useState<"routes" | "flight" | null>(null);
  const [error, setError] = useState<string | null>(null);
  const optionsRef = useRef<HTMLElement>(null);
  const hasPlan = plan !== null;
  // New routes arrive below the request: bring them into view in the card.
  useEffect(() => {
    if (hasPlan) optionsRef.current?.scrollIntoView?.({ block: "start" });
  }, [hasPlan]);

  const choices = useMemo(() => {
    const q = query.trim().toLowerCase();
    return sites.filter((s) => s.id !== origin?.id && (!q || s.name.toLowerCase().includes(q) || s.id.toLowerCase().includes(q)));
  }, [sites, origin, query]);

  async function request() {
    if (!dest || busy) return;
    setBusy("routes");
    setError(null);
    onPlan(null);
    const request_id = uuid();
    const r = await api.routes({ schema_version: "5.0", message_id: uuid(), request_id, aircraft_id: aircraftId, timestamp: new Date().toISOString(), destination_node: dest });
    setBusy(null);
    if (!r.ok) {
      if (isSessionLost(r)) return onSessionLost();
      return setError(failureText(r, "get routes"));
    }
    const resp = r.data;
    if (resp.status !== "ok" || !resp.options?.length) {
      return setError(resp.status === "error" ? `No routes: ${resp.reason ?? "the route service reported an error"}.` : `No route found${resp.reason ? `: ${resp.reason}` : ""}. Choose another destination.`);
    }
    const pick = resp.options.find((o) => o.is_recommended) ?? resp.options[0]!;
    onPlan({ request_id, response: resp, selectedId: pick.option_id });
  }

  async function useRoute() {
    const sel = plan?.response.options.find((o) => o.option_id === plan.selectedId);
    if (!plan || !sel || busy) return;
    setBusy("flight");
    setError(null);
    const r = await api.createFlight({ schema_version: "5.0", message_id: uuid(), request_id: plan.request_id, aircraft_id: aircraftId, option_id: sel.option_id, timestamp: new Date().toISOString() });
    setBusy(null);
    if (!r.ok) {
      if (isSessionLost(r)) return onSessionLost();
      return setError(failureText(r, "start the flight"));
    }
    onPlan(null);
    onFlight(r.data);
  }

  const options = plan?.response.options ?? [];
  const selected = options.find((o) => o.option_id === plan?.selectedId);
  const recommended = options.find((o) => o.is_recommended);
  const shortest = options.find((o) => o.is_shortest);

  return (
    <>
      <section className="card" aria-labelledby="request-title">
        <h2 id="request-title">Where to?</h2>
        <dl className="kv-list">
          <div className="kv">
            <dt>From</dt>
            <dd data-testid="origin">{origin ? origin.name : "Current position"}</dd>
          </div>
          <div className="kv">
            <dt>Departure</dt>
            <dd>Now</dd>
          </div>
        </dl>
        <label className="search-field">
          <span className="sr-only">Search destinations</span>
          <Search size={16} aria-hidden="true" />
          <input type="search" value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Search destinations" aria-label="Search destinations" />
        </label>
        <div role="radiogroup" aria-label="Destination" className="dest-list" data-testid="destinations">
          {choices.map((s) => (
            <label key={s.id} className={`dest ${dest === s.id ? "on" : ""}`}>
              <input type="radio" name="destination" value={s.id} checked={dest === s.id} onChange={() => setDest(s.id)} />
              <span>{s.name}</span>
            </label>
          ))}
          {!choices.length && <p className="muted small">No matching site.</p>}
        </div>
        <button type="button" className="btn primary wide" disabled={!dest || busy !== null} onClick={() => void request()}>
          <Navigation size={16} aria-hidden="true" /> {busy === "routes" ? "Finding routes…" : "Find routes"}
        </button>
      </section>

      {error && (
        <div className="card inline-error" role="alert" data-testid="plan-error">
          <p className="form-error">{error}</p>
          <button type="button" className="btn" onClick={() => void (plan ? useRoute() : request())} disabled={busy !== null}>
            Try again
          </button>
        </div>
      )}

      {plan && (
        <>
          {plan.response.degraded && (
            <p className="degraded" role="status" data-testid="degraded">
              Prediction model unavailable: ranking uses a simple baseline
            </p>
          )}
          <section className="card" aria-labelledby="options-title" ref={optionsRef}>
            <h2 id="options-title">Route options to {siteName(names, plan.response.options[0]?.path.at(-1) ?? dest ?? "")}</h2>
            <div role="radiogroup" aria-label="Route options" className="options" data-testid="options">
              {options.map((o) => {
                const kind = optionKind(o);
                const level = worstLevel(o.segments);
                return (
                  <label key={o.option_id} className={`option ${plan.selectedId === o.option_id ? "on" : ""}`} data-testid={`option-${kind}`} style={{ borderLeftColor: OPTION_COLOR[kind] }}>
                    <input type="radio" name="route-option" value={o.option_id} checked={plan.selectedId === o.option_id} onChange={() => onSelect(o.option_id)} />
                    <span className="option-body">
                      <span className="option-head">
                        <Badges o={o} />
                        {!o.is_recommended && !o.is_shortest && <span className="badge">{BADGE_LABEL.other}</span>}
                      </span>
                      <span className="option-line">
                        AI-predicted arrival <strong>{fmtClock(o.eta.time)}</strong>
                      </span>
                      <span className="option-line muted">
                        (likely {fmtClock(o.eta.p10)} to {fmtClock(o.eta.p90)})
                      </span>
                      <span className="option-line">
                        AI-predicted congestion: <LevelDot level={level} /> {TRAFFIC_LABEL[level]}
                      </span>
                      <span className="option-line">
                        {fmtDuration(o.cost.travel_time_s)} · {fmtNm(o.distance_m)}
                      </span>
                    </span>
                  </label>
                );
              })}
            </div>
            {recommended && shortest && recommended.option_id === shortest.option_id && <p className="agree small">AI agrees with shortest path</p>}
            <div className="go-bar">
              <button type="button" className="btn primary wide go" disabled={!selected || busy !== null} onClick={() => void useRoute()}>
                {busy === "flight" ? "Starting…" : "Go"}
              </button>
            </div>
          </section>

          {recommended && <Compare recommended={recommended} shortest={shortest} />}

          {selected && (
            <section className="card" aria-labelledby="segments-title">
              <h2 id="segments-title">Predicted congestion when you reach each leg</h2>
              <ul className="segments" data-testid="segments">
                {selected.segments.map((s) => (
                  <li key={`${s.from}-${s.to}`}>
                    <LevelDot level={s.level} />
                    <span className="seg-name">
                      {siteName(names, s.from)} to {siteName(names, s.to)}
                    </span>
                    <span className="muted">
                      {fmtClock(s.enter_at)} · {TRAFFIC_LABEL[s.level]}
                    </span>
                  </li>
                ))}
              </ul>
            </section>
          )}

        </>
      )}
    </>
  );
}
