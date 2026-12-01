import { OpsSessionProvider } from "./auth/OpsSession.tsx";
import { DisclaimerProvider } from "./disclaimer/DisclaimerProvider.tsx";
import { AppShell } from "./layout/AppShell.tsx";
import { Landing } from "./landing/Landing.tsx";
import { Login } from "./login/Login.tsx";
import { AircraftPage } from "./ops/aircraft/AircraftPage.tsx";
import { DemoPage } from "./ops/DemoPage.tsx";
import { OpsDashboard } from "./ops/OpsDashboard.tsx";
import { OpsShell } from "./ops/OpsShell.tsx";
import { DevicePage } from "./pilot/DevicePage.tsx";
import { PairPage } from "./pilot/PairPage.tsx";
import { PilotView } from "./pilot/PilotView.tsx";
import { Link, useLocation } from "./router.tsx";

function Routes() {
  const { route } = useLocation();
  switch (route.name) {
    case "landing":
      return <Landing />;
    case "login":
      return <Login />;
    case "ops":
      return (
        <OpsShell>
          <OpsDashboard />
        </OpsShell>
      );
    case "ops-aircraft":
      return (
        <OpsShell>
          <AircraftPage />
        </OpsShell>
      );
    case "ops-demo":
      return (
        <OpsShell>
          <DemoPage />
        </OpsShell>
      );
    case "pilot":
      return <PilotView />;
    case "pilot-pair":
      return <PairPage />;
    case "device":
      return <DevicePage id={route.id} />;
    default:
      return (
        <AppShell>
          <p className="center-note">
            Page not found. <Link to="/">Back to the start</Link>
          </p>
        </AppShell>
      );
  }
}

export function App() {
  return (
    <DisclaimerProvider>
      <OpsSessionProvider>
        <Routes />
      </OpsSessionProvider>
    </DisclaimerProvider>
  );
}
