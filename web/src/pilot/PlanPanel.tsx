/**
 * Before a flight: Favorites / Search / Destinations (browse), the search and destination list, and the route preview
 * (route option cards with the AI-predicted arrival, a big Go button, "Why this route"). Choosing a destination asks for
 * routes straight away.
 */
import { Check, ChevronLeft, ChevronRight, House, Info, Loader2, MapPin, PlaneLanding, Search, Sparkles, TriangleAlert, X } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { api } from "../api/client.ts";
import type { Flight, RouteOption, RouteResponse } from "../api/types.ts";
import { TRAFFIC_COLOR, TRAFFIC_LABEL } from "../shared/colors.ts";
import { fmtClock, fmtDuration } from "../shared/format.ts";
import { failureText, isSessionLost } from "./errors.ts";
import { fmtClockShort, fmtTripNm } from "./guidance.ts";
import { favoriteSites, HORIZON_LINE, optionKind, shortSiteName, siteName, uuid, worstLevel, type Horizon, type Site } from "./helpers.ts";
import { M_PER_NM } from "../shared/format.ts";

export interface Plan {
  request_id: string;
  response: RouteResponse;
  selectedId: string | null;
}

interface Props {
  aircraftId: string;
  origin: Site | null;
  /** where the aircraft is, for ordering the Favorites tiles */
  position: { lat: number; lon: number } | null;
  /** the site this aircraft started the session at */
  homeId: string | null;
  sites: Site[];
  names: ReadonlyMap<string, string>;
  plan: Plan | null;
  /** how far ahead traffic is predicted (the AI sheet's choice) */
  horizon: Horizon;
  /** open the AI sheet (where the horizon is chosen) */
  onOpenAi: () => void;
  onPlan: (p: Plan | null) => void;
  onSelect: (optionId: string) => void;
  onFlight: (f: Flight) => void;
  onSessionLost: () => void;
}

const BADGE_LABEL = { recommended: "Recommended", shortest: "Shortest path", other: "Alternative" } as const;
const TILE_COLORS = ["#00c0ff", "#af6c38", "#8e6bd0"] as const;

function Badges({ o }: { o: RouteOption }) {
  return (
    <span className="o-badges">
      {o.is_recommended && <span className="badge recommended">Recommended</span>}
      {o.is_shortest && <span className="badge">Shortest path</span>}
      {!o.is_recommended && !o.is_shortest && <span className="badge">{BADGE_LABEL.other}</span>}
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
    ["Weight λ (min per unit P)", (o) => `${Math.round(o.cost.lambda / 60)}`],
    ["Total cost C = T + λ·P", (o) => fmtDuration(o.cost.total)],
    ["ETA", (o) => fmtClock(o.eta.time)],
  ];
  return (
    <section className="why" aria-label="Why this route" data-testid="compare">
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

/** "8 min", "1h 35m": the AI-predicted travel time on a Favorites tile. */
export function fmtTileTime(seconds: number): string {
  const m = Math.max(1, Math.round(seconds / 60));
  return m < 60 ? `${m} min` : `${Math.floor(m / 60)}h ${String(m % 60).padStart(2, "0")}m`;
}

/** AI-predicted travel time to each tile's site (the recommended option of a route request), once per origin. undefined = loading, null = unavailable. */
function useTileTimes(aircraftId: string, ids: readonly string[], enabled: boolean, horizon: Horizon): Map<string, string | null> {
  const [times, setTimes] = useState<Map<string, string | null>>(new Map());
  const key = ids.join("|");
  useEffect(() => {
    if (!enabled || !ids.length) return;
    let canceled = false;
    setTimes(new Map());
    for (const id of ids) {
      void api
        .routes({ schema_version: "5.0", message_id: uuid(), request_id: uuid(), aircraft_id: aircraftId, timestamp: new Date().toISOString(), destination_node: id, traffic_horizon_min: horizon })
        .then((r) => {
          if (canceled) return;
          const opts = r.ok && r.data.status === "ok" ? r.data.options : [];
          const pick = opts.find((o) => o.is_recommended) ?? opts[0];
          setTimes((m) => new Map(m).set(id, pick ? fmtTileTime(pick.cost.travel_time_s) : null));
        });
    }
    return () => {
      canceled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [aircraftId, key, enabled, horizon]);
  return times;
}

type View = "browse" | "search" | "dest";

export function PlanPanel({ aircraftId, origin, position, homeId, sites, names, plan, horizon, onOpenAi, onPlan, onSelect, onFlight, onSessionLost }: Props) {
  const [view, setView] = useState<View>("browse");
  const [why, setWhy] = useState(false);
  const [query, setQuery] = useState("");
  const [busy, setBusy] = useState<"routes" | "flight" | null>(null);
  const [busyDest, setBusyDest] = useState<string | null>(null);
  const [lastDest, setLastDest] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const searchRef = useRef<HTMLInputElement>(null);
  const hasPlan = plan !== null;

  useEffect(() => {
    if (view === "search") searchRef.current?.focus();
  }, [view]);
  useEffect(() => {
    if (!hasPlan) setWhy(false);
  }, [hasPlan]);

  const choices = useMemo(() => {
    const q = view === "search" ? query.trim().toLowerCase() : "";
    return sites.filter((s) => s.id !== origin?.id && (!q || s.name.toLowerCase().includes(q) || s.id.toLowerCase().includes(q)));
  }, [sites, origin, query, view]);

  const tiles = useMemo(() => favoriteSites(sites, position, homeId, origin?.id ?? null), [sites, position, homeId, origin]);
  const tileTimes = useTileTimes(
    aircraftId,
    useMemo(() => tiles.map((t) => t.id), [tiles]),
    !hasPlan && view === "browse",
    horizon,
  );

  /** The newest route request wins: an answer to an older one (the horizon changed meanwhile) is dropped. */
  const seq = useRef(0);
  /** `again`: the same destination asked again (the horizon changed): the options stay on screen until the new ones arrive. */
  async function request(dest: string, again = false) {
    if (busy && !again) return;
    const mine = ++seq.current;
    setBusy("routes");
    setBusyDest(dest);
    setLastDest(dest);
    setError(null);
    if (!again) onPlan(null);
    const request_id = uuid();
    const r = await api.routes({ schema_version: "5.0", message_id: uuid(), request_id, aircraft_id: aircraftId, timestamp: new Date().toISOString(), destination_node: dest, traffic_horizon_min: horizon });
    if (mine !== seq.current) return;
    setBusy(null);
    setBusyDest(null);
    if (!r.ok) {
      if (isSessionLost(r)) return onSessionLost();
      setView((v) => (v === "browse" ? "dest" : v));
      return setError(failureText(r, "get routes"));
    }
    const resp = r.data;
    if (resp.status !== "ok" || !resp.options?.length) {
      setView((v) => (v === "browse" ? "dest" : v));
      return setError(resp.status === "error" ? `No routes: ${resp.reason ?? "the route service reported an error"}.` : `No route found${resp.reason ? `: ${resp.reason}` : ""}. Choose another destination.`);
    }
    const pick = resp.options.find((o) => o.is_recommended) ?? resp.options[0]!;
    onPlan({ request_id, response: resp, selectedId: pick.option_id });
  }

  // Changing the horizon while options are shown asks again for the same destination (a new request id; the selection resets).
  const shownHorizon = useRef(horizon);
  const planDest = plan?.response.options[0]?.path.at(-1) ?? null;
  useEffect(() => {
    if (shownHorizon.current === horizon) return;
    shownHorizon.current = horizon;
    if (planDest) void request(planDest, true);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [horizon]);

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

  function back() {
    setError(null);
    setWhy(false);
    onPlan(null);
    setView("browse");
  }

  const options = plan?.response.options ?? [];
  const selected = options.find((o) => o.option_id === plan?.selectedId);
  const recommended = options.find((o) => o.is_recommended);
  const shortest = options.find((o) => o.is_shortest);
  const destName = siteName(names, plan?.response.options[0]?.path.at(-1) ?? "");

  const errorCard = error && (
    <div className="card inline-error" role="alert" data-testid="plan-error">
      <TriangleAlert size={20} aria-hidden="true" />
      <p className="form-error">{error}</p>
      <button type="button" className="btn small-btn" onClick={() => void (plan ? useRoute() : request(lastDest ?? ""))} disabled={busy !== null || (!plan && !lastDest)}>
        Try again
      </button>
    </div>
  );

  // ------------------------------------------------------------------------------------------------ S3b why this route
  if (plan && why && recommended) {
    return (
      <div className="col" data-view="why">
        <div className="card head-card">
          <button type="button" className="round-small" onClick={() => setWhy(false)} aria-label="Back to the route options">
            <ChevronLeft aria-hidden="true" />
          </button>
          <h2 id="why-title">Why this route</h2>
        </div>
        <div className="card scroll-card">
          <Compare recommended={recommended} shortest={shortest} />
          {selected && (
            <>
              <h3>Predicted congestion when you reach each leg</h3>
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
            </>
          )}
        </div>
      </div>
    );
  }

  // ------------------------------------------------------------------------------------------------ S3 route preview
  if (plan) {
    return (
      <div className="col" data-view="preview">
        <div className="card head-card">
          <button type="button" className="round-small" onClick={back} aria-label="Back to destinations">
            <ChevronLeft aria-hidden="true" />
          </button>
          <div className="head-text">
            <h2 id="options-title">To {destName}</h2>
            <span className="from">
              From <span data-testid="origin">{origin ? origin.name : "Current position"}</span>
            </span>
          </div>
        </div>
        {plan.response.degraded && (
          <p className="card degraded" role="status" data-testid="degraded">
            Prediction model unavailable: ranking uses a simple baseline
          </p>
        )}
        {errorCard}
        <button type="button" className="horizon-line" onClick={onOpenAi} data-testid="horizon-line">
          {HORIZON_LINE[horizon]}
        </button>
        <div role="radiogroup" aria-label="Route options" className="options" data-testid="options">
          {options.map((o) => {
            const kind = optionKind(o);
            const level = worstLevel(o.segments);
            const on = plan.selectedId === o.option_id;
            const minutes = Math.round(o.cost.travel_time_s / 60);
            return (
              <label key={o.option_id} className={`option ${on ? "on" : ""} kind-${kind}`} data-testid={`option-${kind}`}>
                <input type="radio" name="route-option" value={o.option_id} checked={on} onChange={() => onSelect(o.option_id)} />
                <span className="swatch" aria-hidden="true" />
                <span className="o-body">
                  <span className="o-top">
                    <Badges o={o} />
                    {on && <Check className="o-check" aria-hidden="true" />}
                  </span>
                  <span className="o-main" aria-hidden="true">
                    <span className="ai-mark">
                      <Sparkles size={14} /> AI
                    </span>
                    <b className="o-time">{fmtClockShort(o.eta.time)}</b>
                    <span className="o-unit">arrival</span>
                    <span className="o-trip">
                      <b>{minutes}</b> <span className="o-unit">min</span> <b>{fmtTripNm(o.distance_m)}</b> <span className="o-unit">NM</span>
                    </span>
                  </span>
                  <span className="o-likely" aria-hidden="true">
                    likely {fmtClockShort(o.eta.p10)} to {fmtClockShort(o.eta.p90)}
                  </span>
                  <span className="o-cong" aria-hidden="true">
                    <LevelDot level={level} /> {TRAFFIC_LABEL[level]} congestion
                  </span>
                  <span className="sr-only">
                    AI-predicted arrival {fmtClock(o.eta.time)} (likely {fmtClock(o.eta.p10)} to {fmtClock(o.eta.p90)}). AI-predicted congestion: {TRAFFIC_LABEL[level]}. {fmtDuration(o.cost.travel_time_s)}, {(o.distance_m / M_PER_NM).toFixed(1)} NM.
                  </span>
                </span>
              </label>
            );
          })}
          {recommended && shortest && recommended.option_id === shortest.option_id && (
            <p className="agree-row" data-testid="agree">
              AI agrees with shortest path
            </p>
          )}
        </div>
        <button type="button" className="row-card row-why" onClick={() => setWhy(true)} disabled={!recommended}>
          <Info className="row-icon" aria-hidden="true" />
          <span className="row-label">Why this route</span>
          <ChevronRight className="row-chev" aria-hidden="true" />
        </button>
        <button type="button" className="go-btn" disabled={!selected || busy !== null} onClick={() => void useRoute()}>
          {busy === "flight" ? (
            <>
              <Loader2 className="spin" aria-hidden="true" /> Starting…
            </>
          ) : (
            "Go"
          )}
        </button>
      </div>
    );
  }

  // ------------------------------------------------------------------------------------------------ S2 search / destinations
  if (view !== "browse") {
    return (
      <div className="col" data-view={view}>
        <p className="sr-only">
          From <span data-testid="origin">{origin ? origin.name : "Current position"}</span>
        </p>
        <div className="card list-card">
          <div className="list-head">
            <button
              type="button"
              className="round-small"
              onClick={() => {
                setView("browse");
                setQuery("");
                setError(null);
              }}
              aria-label="Back"
            >
              <ChevronLeft aria-hidden="true" />
            </button>
            {view === "search" ? (
              <label className="search-field">
                <span className="sr-only">Search destinations</span>
                <Search size={20} aria-hidden="true" />
                <input ref={searchRef} type="search" value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Search destinations" aria-label="Search destinations" />
                {query && (
                  <button type="button" className="clear" aria-label="Clear search" onClick={() => setQuery("")}>
                    <X size={18} aria-hidden="true" />
                  </button>
                )}
              </label>
            ) : (
              <h2 id="dest-title">Destinations</h2>
            )}
          </div>
          {errorCard}
          <div className="dest-list" data-testid="destinations">
            {choices.map((s) => (
              <button key={s.id} data-site-id={s.id} type="button" className={`dest ${lastDest === s.id && busyDest === s.id ? "on" : ""}`} onClick={() => void request(s.id)} disabled={busy !== null}>
                <MapPin className="row-icon" aria-hidden="true" />
                <span className="dest-name">{s.name}</span>
                {busyDest === s.id && <Loader2 className="spin dest-spin" aria-hidden="true" />}
              </button>
            ))}
            {!choices.length && <p className="muted none">No matching site.</p>}
          </div>
        </div>
      </div>
    );
  }

  // ------------------------------------------------------------------------------------------------ S1 browse
  return (
    <div className="col" data-view="browse">
      <p className="sr-only">
        From <span data-testid="origin">{origin ? origin.name : "Current position"}</span>
      </p>
      <section className="card fav-card" aria-labelledby="fav-title">
        <h2 id="fav-title">Favorites</h2>
        <div className="tiles" style={{ gridTemplateColumns: `repeat(${Math.max(1, tiles.length)}, minmax(0, 1fr))` }}>
          {tiles.map((t, i) => {
            const time = tileTimes.get(t.id);
            const Icon = t.id === homeId ? House : PlaneLanding;
            return (
              <button key={t.id} data-site-id={t.id} type="button" className="tile" onClick={() => void request(t.id)} disabled={busy !== null} aria-label={time ? `${t.name}, ${time}` : t.name}>
                <span className="tile-disc" style={{ background: TILE_COLORS[i % TILE_COLORS.length] }}>
                  {busyDest === t.id ? <Loader2 className="spin" aria-hidden="true" /> : <Icon aria-hidden="true" />}
                </span>
                <span className="tile-name">{shortSiteName(t.name)}</span>
                <span className="tile-time">{time === undefined ? "…" : (time ?? "")}</span>
              </button>
            );
          })}
        </div>
      </section>
      <div className="grow" />
      <button type="button" className="row-card" onClick={() => setView("search")}>
        <Search className="row-icon" aria-hidden="true" />
        <span className="row-label">Search</span>
      </button>
      <button type="button" className="row-card" onClick={() => setView("dest")}>
        <MapPin className="row-icon" aria-hidden="true" />
        <span className="row-label">Destinations</span>
      </button>
    </div>
  );
}
