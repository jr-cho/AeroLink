/** The Ops Simulation panel: the current scenario and state, a scenario picker and Restart. */
import { useCallback, useEffect, useState } from "react";
import { api } from "../api/client.ts";
import type { ScenarioList } from "../api/types.ts";

export function SimulationPanel() {
  const [list, setList] = useState<ScenarioList | null>(null);
  const [choice, setChoice] = useState("");
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);

  const load = useCallback(async () => {
    const r = await api.scenarios();
    if (r.ok) {
      setList(r.data);
      setChoice((c) => c || r.data.current);
    }
  }, []);
  useEffect(() => {
    void load();
  }, [load]);

  const restart = useCallback(async () => {
    if (!choice) return;
    setBusy(true);
    setMsg(null);
    const r = await api.setScenario(choice);
    setBusy(false);
    setMsg(r.ok ? { ok: true, text: `Restarted ${choice}.` } : { ok: false, text: `Could not restart the scenario: ${r.error}` });
    if (r.ok) void load();
  }, [choice, load]);

  return (
    <section className="card sim-panel" data-testid="scenario-panel" aria-label="Simulation">
      <h2>Simulation</h2>
      <p className="kv">
        <span>Scenario</span>
        <strong data-testid="scenario-current">{list?.current ?? "unknown"}</strong>
      </p>
      <p className="kv">
        <span>State</span>
        <strong data-testid="scenario-state">{list?.state ?? "unknown"}</strong>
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
          <button type="button" className="btn" disabled={busy || !choice} onClick={() => void restart()}>
            Restart
          </button>
        </div>
      ) : (
        <p className="muted">Scenario list unavailable.</p>
      )}
      <p className="muted">Restart sends every demo aircraft back to its home pad.</p>
      {msg && (
        <p className={msg.ok ? "note-ok" : "form-error"} role="status">
          {msg.text}
        </p>
      )}
    </section>
  );
}
