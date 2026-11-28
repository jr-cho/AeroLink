/** The two top-right sheets: Settings (appearance, connection, aircraft, leave) and the AI explainer. */
import { LogOut, Sparkles, X } from "lucide-react";
import { useEffect, useRef, type ReactNode } from "react";
import { useDisclaimer } from "../disclaimer/DisclaimerProvider.tsx";
import { TRAFFIC_COLOR, TRAFFIC_LABEL } from "../shared/colors.ts";
import { fmtDuration } from "../shared/format.ts";
import { AI_ERROR_S, BASELINE_ERROR_S } from "./aiFacts.ts";
import { HORIZONS, HORIZON_LABEL, type Horizon } from "./helpers.ts";
import type { Appearance } from "./night.ts";

export type Connection = "live" | "reconnecting" | "offline";
const CONNECTION_LABEL: Record<Connection, string> = { live: "Live", reconnecting: "Reconnecting…", offline: "Offline" };
const DOT_CLASS: Record<Connection, string> = { live: "", reconnecting: "warn", offline: "bad" };

function Sheet({ title, icon, onClose, children, testId }: { title: string; icon?: ReactNode; onClose: () => void; children: ReactNode; testId: string }) {
  const closeRef = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    closeRef.current?.focus();
    const key = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", key);
    return () => window.removeEventListener("keydown", key);
  }, [onClose]);
  return (
    <div className="sheet-layer">
      <button type="button" className="sheet-scrim" aria-label={`Close ${title}`} tabIndex={-1} onClick={onClose} />
      <section className="card sheet-card" role="dialog" aria-modal="false" aria-labelledby={`${testId}-title`} data-testid={testId}>
        <header className="sheet-head">
          <h2 id={`${testId}-title`}>
            {icon} {title}
          </h2>
          <button ref={closeRef} type="button" className="round-small" onClick={onClose} aria-label={`Close ${title}`}>
            <X aria-hidden="true" />
          </button>
        </header>
        <div className="sheet-body">{children}</div>
      </section>
    </div>
  );
}

const MODES: { id: Appearance; label: string }[] = [
  { id: "auto", label: "Auto" },
  { id: "day", label: "Day" },
  { id: "night", label: "Night" },
];

export function SettingsSheet({ mode, onMode, connection, callsign, aircraftId, leaving, onLeave, onClose }: { mode: Appearance; onMode: (m: Appearance) => void; connection: Connection; callsign: string; aircraftId: string; leaving: boolean; onLeave: () => void; onClose: () => void }) {
  return (
    <Sheet title="Settings" onClose={onClose} testId="settings-sheet">
      <div className="s-row">
        <span className="s-label" id="appearance-label">
          Appearance
        </span>
        <div className="segmented" role="radiogroup" aria-labelledby="appearance-label" data-testid="appearance">
          {MODES.map((m) => (
            <button key={m.id} type="button" role="radio" aria-checked={mode === m.id} className={mode === m.id ? "on" : ""} onClick={() => onMode(m.id)} data-testid={`appearance-${m.id}`}>
              {m.label}
            </button>
          ))}
        </div>
      </div>
      <div className="s-row s-inline">
        <span className="s-label">Connection</span>
        <span className={`status-dot ${DOT_CLASS[connection]}`} role="status" aria-label={CONNECTION_LABEL[connection]} data-testid="connection" data-state={connection}>
          <i aria-hidden="true" />
          <span>{CONNECTION_LABEL[connection]}</span>
        </span>
      </div>
      <div className="s-row s-inline" data-testid="pilot-bar">
        <span className="s-label">Aircraft</span>
        <span className="s-aircraft">
          <strong data-testid="pilot-callsign">{callsign}</strong>
          <span className="muted mono" data-testid="pilot-aircraft-id">
            {aircraftId}
          </span>
        </span>
      </div>
      <button type="button" className="s-leave" onClick={onLeave} disabled={leaving}>
        <LogOut aria-hidden="true" /> Leave aircraft
      </button>
    </Sheet>
  );
}

export function AiSheet({ horizon, onHorizon, flying, onClose }: { horizon: Horizon; onHorizon: (h: Horizon) => void; flying: boolean; onClose: () => void }) {
  const { banner } = useDisclaimer();
  return (
    <Sheet title="AI" icon={<Sparkles aria-hidden="true" />} onClose={onClose} testId="ai-sheet">
      <div className="ai-block" data-testid="horizon-block">
        <h3 id="horizon-label">Traffic prediction</h3>
        {flying ? (
          <p data-testid="horizon-flying">While you fly, AeroLink chooses: your route is colored by the traffic predicted for when you reach each corridor.</p>
        ) : (
          <>
            <div className="segmented horizon-seg" role="radiogroup" aria-labelledby="horizon-label" data-testid="horizon">
              {HORIZONS.map((h) => (
                <button key={h} type="button" role="radio" aria-checked={horizon === h} className={horizon === h ? "on" : ""} onClick={() => onHorizon(h)} data-testid={`horizon-${h}`}>
                  {HORIZON_LABEL[h]}
                </button>
              ))}
            </div>
            <p className="horizon-help">How far ahead the AI predicts traffic for the map and your route options.</p>
          </>
        )}
      </div>
      <div className="ai-block">
        <h3>What it predicts</h3>
        <p>When you&rsquo;ll arrive (with a likely range) and how busy each corridor ahead will be when you get there.</p>
      </div>
      <div className="ai-block">
        <h3>How it learned</h3>
        <p>A LightGBM model trained on simulated flights across Central Florida&rsquo;s corridors, plus observed speeds of other aircraft right now.</p>
      </div>
      <div className="ai-block">
        <h3>How well it does</h3>
        <p data-testid="ai-accuracy">
          Typical arrival error about {fmtDuration(AI_ERROR_S)}, against {fmtDuration(BASELINE_ERROR_S)} for a simple constant-speed estimate, on held-out simulated flights.
        </p>
      </div>
      <div className="ai-block">
        <h3>What the colors mean</h3>
        <p>Green, amber and red corridors are light, moderate and heavy predicted traffic.</p>
        <ul className="ai-legend" aria-label="Corridor colors">
          {(["low", "moderate", "heavy"] as const).map((l) => (
            <li key={l}>
              <span className="chip-dot" style={{ background: TRAFFIC_COLOR[l] }} aria-hidden="true" /> {TRAFFIC_LABEL[l]}
            </li>
          ))}
        </ul>
      </div>
      <div className="ai-block">
        <h3>Limits</h3>
        <p>Advisory only: it can be wrong or late, and it never controls the aircraft. While you fly it may offer a faster route when corridors ahead are slow; you decide.</p>
      </div>
      <p className="ai-advisory" data-testid="ai-advisory">
        {banner}
      </p>
    </Sheet>
  );
}
