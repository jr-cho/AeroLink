/** `/ops`: the Simulation panel above the Aircraft (QR) page. */
import { AircraftPage } from "./aircraft/AircraftPage.tsx";
import { SimulationPanel } from "./SimulationPanel.tsx";

export function OpsPage() {
  return (
    <>
      <div className="page sim-wrap">
        <SimulationPanel />
      </div>
      <AircraftPage />
    </>
  );
}
