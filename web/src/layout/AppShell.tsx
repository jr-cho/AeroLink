/** Header + page + the persistent disclaimer line (visible on every view). */
import { LogOut } from "lucide-react";
import type { ReactNode } from "react";
import { useOpsSession } from "../auth/OpsSession.tsx";
import { useDisclaimer } from "../disclaimer/DisclaimerProvider.tsx";
import { navigate } from "../router.tsx";
import { Brand } from "./Brand.tsx";
import { useReadyz } from "./useReadyz.ts";

export function DisclaimerBar() {
  const { banner } = useDisclaimer();
  return (
    <footer className="disclaimer-bar" role="contentinfo">
      <span data-testid="disclaimer-line">{banner}</span>
      <span className="attribution">Map: OpenStreetMap · Protomaps</span>
    </footer>
  );
}

function OpsHeaderTools() {
  const { state, logout } = useOpsSession();
  const ready = useReadyz(state.status === "authed");
  return (
    <>
      <div className="header-spacer" />
      {ready && (
        <span className={`pill ${ready.degraded ? "warn" : "ok"}`} data-testid="forecaster-badge" title={`Forecaster: ${ready.forecaster}`}>
          {ready.degraded ? "Fallback model (cv)" : ready.forecaster === "aerolink-gbm" ? "AI model" : `Model: ${ready.forecaster}`}
        </span>
      )}
      {state.status === "authed" && (
        <>
          <span className="whoami" data-testid="whoami">
            {state.me.username}
          </span>
          <button
            type="button"
            className="btn ghost"
            onClick={async () => {
              await logout();
              navigate("/login");
            }}
          >
            <LogOut size={16} aria-hidden="true" /> Log out
          </button>
        </>
      )}
    </>
  );
}

export function AppShell({ children, ops = false, immersive = false }: { children: ReactNode; ops?: boolean; immersive?: boolean }) {
  return (
    <div className={immersive ? "app immersive" : "app"}>
      {!immersive && (
      <header className="app-header">
        <Brand />
        {ops ? <OpsHeaderTools /> : <div className="header-spacer" />}
      </header>
      )}
      <main className="app-main">{children}</main>
      <DisclaimerBar />
    </div>
  );
}
