/** `/device/:id?code=…`: what the phone camera opens from an aircraft's QR code (D16, D18). */
import { Loader2 } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "../api/client.ts";
import { AppShell } from "../layout/AppShell.tsx";
import { Link, navigate } from "../router.tsx";
import { normalizeCode } from "./helpers.ts";
import { pairErrorText } from "./pairErrors.ts";

type State = { kind: "connecting" } | { kind: "error"; text: string; canRetry: boolean };

export function DevicePage({ id }: { id: string }) {
  const [state, setState] = useState<State>({ kind: "connecting" });
  const code = useRef<string | null>(null);
  const started = useRef(false);

  const run = useCallback(async () => {
    setState({ kind: "connecting" });
    const r = await api.pair(id, code.current ?? "");
    if (r.ok) {
      navigate("/pilot", { replace: true });
      return;
    }
    setState({ kind: "error", text: pairErrorText(r), canRetry: r.status === 0 || r.status >= 500 });
  }, [id]);

  useEffect(() => {
    if (started.current) return;
    started.current = true;
    const raw = new URLSearchParams(location.search).get("code");
    // The code is a credential: take it out of the address bar, history and any later share.
    history.replaceState(null, "", location.pathname);
    if (!raw) {
      setState({ kind: "error", text: "This link has no pairing code. Scan the aircraft's QR code again, or enter the code by hand.", canRetry: false });
      return;
    }
    code.current = normalizeCode(raw);
    void run();
  }, [run]);

  return (
    <AppShell>
      <div className="pilot-center" data-testid="device-page">
        {state.kind === "connecting" ? (
          <p className="pilot-connecting" role="status">
            <Loader2 className="spin" size={22} aria-hidden="true" /> Connecting to {id}…
          </p>
        ) : (
          <div className="card pilot-error-card">
            <h1>Could not pair</h1>
            <p className="form-error" role="alert" data-testid="pair-error">
              {state.text}
            </p>
            <div className="row">
              {state.canRetry && (
                <button type="button" className="btn primary" onClick={() => void run()}>
                  Try again
                </button>
              )}
              <Link to="/pilot/pair" className="btn">
                Enter a code by hand
              </Link>
              <Link to="/" className="btn">
                Back to the start
              </Link>
            </div>
          </div>
        )}
      </div>
    </AppShell>
  );
}
