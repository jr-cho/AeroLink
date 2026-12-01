/**
 * The one-time acknowledgement modal, shared by Ops (EPIC-06) and Pilot (EPIC-07). It shows the text for its side from
 * `GET /api/disclaimer` and calls the acknowledgement the caller passes in (Ops: `POST /api/auth/ack`, Pilot:
 * `POST /api/pilot/ack`). It cannot be dismissed any other way.
 */
import { ShieldAlert } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { useDisclaimer } from "./DisclaimerProvider.tsx";

export interface DisclaimerModalProps {
  side: "ops" | "pilot";
  /** Called with the disclaimer version being acknowledged. Resolve `{ok:false, error}` to show a retryable error. */
  onAcknowledge: (version: string) => Promise<{ ok: boolean; error?: string }>;
}

export function DisclaimerModal({ side, onAcknowledge }: DisclaimerModalProps) {
  const { disclaimer, failed, refresh } = useDisclaimer();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const button = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    if (disclaimer) button.current?.focus();
  }, [disclaimer]);

  const text = disclaimer ? disclaimer[side] : null;

  async function accept() {
    if (!disclaimer || busy) return;
    setBusy(true);
    setError(null);
    const r = await onAcknowledge(disclaimer.version);
    setBusy(false);
    if (!r.ok) setError(r.error ?? "Could not record your acknowledgement. Try again.");
  }

  return (
    <div className="modal-backdrop" role="presentation">
      <div className="modal" role="dialog" aria-modal="true" aria-labelledby="disclaimer-title" data-testid="disclaimer-modal">
        <div className="modal-icon" aria-hidden="true">
          <ShieldAlert size={26} />
        </div>
        <h2 id="disclaimer-title">Before you continue</h2>
        {text ? (
          <p className="modal-text" data-testid="disclaimer-text">
            {text}
          </p>
        ) : failed ? (
          <>
            <p className="modal-text">The advisory text could not be loaded. It has to be shown before you can continue.</p>
            <button type="button" className="btn" onClick={() => void refresh()}>
              Try again
            </button>
          </>
        ) : (
          <p className="modal-text muted">Loading…</p>
        )}
        {error && (
          <p className="form-error" role="alert">
            {error}
          </p>
        )}
        <div className="modal-actions">
          <button ref={button} type="button" className="btn primary" disabled={!text || busy} onClick={() => void accept()}>
            {busy ? "Saving…" : "I understand"}
          </button>
        </div>
      </div>
    </div>
  );
}
