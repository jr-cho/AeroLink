import { useEffect } from "react";
import { OpsSessionProvider } from "./auth/OpsSession.tsx";
import { DisclaimerProvider } from "./disclaimer/DisclaimerProvider.tsx";
import { AppShell } from "./layout/AppShell.tsx";
import { Landing } from "./landing/Landing.tsx";
import { Login } from "./login/Login.tsx";
import { OpsPage } from "./ops/OpsPage.tsx";
import { OpsShell } from "./ops/OpsShell.tsx";
import { DevicePage } from "./pilot/DevicePage.tsx";
import { PairPage } from "./pilot/PairPage.tsx";
import { PilotView } from "./pilot/PilotView.tsx";
import { Link, navigate, useLocation } from "./router.tsx";

/** Old `/ops/aircraft` and `/ops/demo` links land on `/ops`. */
function RedirectToOps() {
  useEffect(() => navigate("/ops", { replace: true }), []);
  return null;
}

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
          <OpsPage />
        </OpsShell>
      );
    case "ops-legacy":
      return <RedirectToOps />;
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
