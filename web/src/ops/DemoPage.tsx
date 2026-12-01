/** `/ops/demo`: the evaluation and scenario panels, moved off the Operations tab unchanged. */
import { useLive } from "../live/LiveProvider.tsx";
import { AccuracyPanel, FlightResults, ScenarioPanel } from "./panels.tsx";

export function DemoPage() {
  const { snapshot } = useLive();
  return (
    <div className="page demo-page" data-testid="demo-page">
      <div className="page-head">
        <h1>Demo</h1>
        <p className="muted">How the AI predictions compare with what happened, and the simulation controls.</p>
      </div>
      <div className="demo-grid">
        <AccuracyPanel />
        <FlightResults snapshot={snapshot} />
        <ScenarioPanel snapshot={snapshot} />
      </div>
    </div>
  );
}
