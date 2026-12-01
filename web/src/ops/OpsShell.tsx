/** Everything under /ops: login guard, the one-time Ops disclaimer gate, and the live socket. */
import { useEffect, type ReactNode } from "react";
import { useOpsSession } from "../auth/OpsSession.tsx";
import { DisclaimerModal } from "../disclaimer/DisclaimerModal.tsx";
import { useDisclaimer } from "../disclaimer/DisclaimerProvider.tsx";
import { AppShell } from "../layout/AppShell.tsx";
import { LiveProvider } from "../live/LiveProvider.tsx";
import { navigate, useLocation } from "../router.tsx";

export function OpsShell({ children }: { children: ReactNode }) {
  const { state, acknowledge, refresh } = useOpsSession();
  const { disclaimer } = useDisclaimer();
  const { pathname, search } = useLocation();

  useEffect(() => {
    if (state.status === "anon") navigate(`/login?next=${encodeURIComponent(pathname + search)}`, { replace: true });
  }, [state.status, pathname, search]);

  if (state.status !== "authed") {
    return (
      <AppShell>
        <p className="center-note muted">Checking your session…</p>
      </AppShell>
    );
  }
  const needsAck = disclaimer === null || state.me.disclaimer_ack_version !== disclaimer.version;
  return (
    <LiveProvider enabled={!needsAck} onUnauthorized={() => void refresh()}>
      <AppShell ops>
        <div className="ops-gate" inert={needsAck} aria-hidden={needsAck || undefined}>
          {children}
        </div>
        {needsAck && <DisclaimerModal side="ops" onAcknowledge={acknowledge} />}
      </AppShell>
    </LiveProvider>
  );
}
