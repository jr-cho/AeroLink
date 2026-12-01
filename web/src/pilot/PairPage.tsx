/** `/pilot/pair`: scan the aircraft's QR code with the camera in the page, or type the aircraft ID and code. */
import { Camera, Loader2 } from "lucide-react";
import { useEffect, useRef, useState, type FormEvent } from "react";
import { api } from "../api/client.ts";
import { AppShell } from "../layout/AppShell.tsx";
import { Link, navigate } from "../router.tsx";
import { normalizeCode } from "./helpers.ts";
import { pairErrorText } from "./pairErrors.ts";
import { cameraMessage, checkAircraftUrl, startScanner } from "./scan.ts";
import "./pilot.css";

function Scanner({ onCode }: { onCode: (url: URL) => void }) {
  const view = useRef<HTMLDivElement>(null);
  const latest = useRef(onCode);
  latest.current = onCode;
  const [state, setState] = useState<"starting" | "on" | "failed">("starting");
  const [message, setMessage] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    const el = view.current;
    if (!el) return;
    let cancelled = false;
    let stop: (() => void) | null = null;
    setState("starting");
    setMessage(null);
    startScanner(el, checkAircraftUrl, (url) => latest.current(url), (text) => !cancelled && setMessage(text))
      .then((s) => {
        if (cancelled) s();
        else {
          stop = s;
          setState("on");
        }
      })
      .catch((e: unknown) => {
        if (cancelled) return;
        setState("failed");
        setMessage(cameraMessage(e));
      });
    return () => {
      cancelled = true;
      stop?.();
    };
  }, [attempt]);

  return (
    <section className="card scan-card" aria-labelledby="scan-title">
      <h2 id="scan-title">Scan the QR code</h2>
      <div ref={view} className="scan-view" data-testid="scan-view" data-state={state}>
        {state !== "on" && (
          <div className="scan-placeholder">
            {state === "starting" ? <Loader2 className="spin" size={26} aria-hidden="true" /> : <Camera size={26} aria-hidden="true" />}
            <span>{state === "starting" ? "Starting the camera…" : "Camera not available"}</span>
          </div>
        )}
        {state === "on" && <div className="scan-frame" aria-hidden="true" />}
      </div>
      {message && (
        <p className={state === "failed" ? "form-error" : "muted"} role="status" data-testid="scan-message">
          {message}
        </p>
      )}
      {state === "failed" && (
        <button type="button" className="btn" onClick={() => setAttempt((n) => n + 1)}>
          Try the camera again
        </button>
      )}
    </section>
  );
}

export function PairPage() {
  const [aircraftId, setAircraftId] = useState("");
  const [code, setCode] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function submit(e: FormEvent) {
    e.preventDefault();
    if (busy) return;
    setBusy(true);
    setError(null);
    const r = await api.pair(aircraftId.trim(), normalizeCode(code));
    setBusy(false);
    if (r.ok) navigate("/pilot", { replace: true });
    else setError(pairErrorText(r));
  }

  return (
    <AppShell>
      <div className="page pair-page" data-testid="pair-page">
        <div className="page-head">
          <h1>Pair with an aircraft</h1>
          <p className="muted">Scan the QR code on the aircraft, or enter its ID and code. No account is needed.</p>
        </div>
        <div className="pair-grid">
          <Scanner onCode={(url) => navigate(url.pathname + url.search)} />
          <form className="card" onSubmit={(e) => void submit(e)} aria-labelledby="manual-title">
            <h2 id="manual-title">Or enter the code</h2>
            <label>
              Aircraft ID
              <input value={aircraftId} onChange={(e) => setAircraftId(e.target.value)} autoComplete="off" autoCapitalize="none" spellCheck={false} placeholder="demo-01" />
            </label>
            <label>
              Pairing code
              <input value={code} onChange={(e) => setCode(e.target.value)} autoComplete="off" autoCapitalize="characters" spellCheck={false} placeholder="10 characters" aria-describedby="code-hint" />
            </label>
            <p id="code-hint" className="muted small">
              Capital letters, spaces and dashes don&apos;t matter.
            </p>
            {error && (
              <p className="form-error" role="alert" data-testid="pair-error">
                {error}
              </p>
            )}
            <button type="submit" className="btn primary" disabled={busy || !aircraftId.trim() || !normalizeCode(code)}>
              {busy ? "Pairing…" : "Pair"}
            </button>
            <Link to="/" className="muted small">
              Back to the start
            </Link>
          </form>
        </div>
      </div>
    </AppShell>
  );
}
