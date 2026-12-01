/** `/ops/aircraft` (D17): every pairable aircraft with its QR, live status, full-screen, print and rotate. */
import { Maximize2, Printer, RotateCw, X } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api } from "../../api/client.ts";
import type { AircraftRow } from "../../api/types.ts";
import { useLive } from "../../live/LiveProvider.tsx";
import { fmtAgo } from "../../shared/format.ts";

const POLL_MS = 5000;

/** The backend answers 409 `code_not_recoverable` for a code that exists only as a hash (units, always): then there is no QR to show. */
function QrImage({ id, nonce, callsign, big, hidden }: { id: string; nonce: number; callsign: string; big?: boolean; hidden?: boolean }) {
  const [failed, setFailed] = useState(false);
  useEffect(() => setFailed(false), [nonce]);
  if (hidden || failed)
    return (
      <p className="qr-missing muted" data-testid="qr-once">
        QR shown once at provisioning
      </p>
    );
  return <img onError={() => setFailed(true)} className={big ? "qr qr-big" : "qr"} src={`${api.qrUrl(id)}?v=${nonce}`} alt={`QR code to pair with ${callsign}`} />;
}

function Overlay({ label, onClose, children }: { label: string; onClose: () => void; children: React.ReactNode }) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    document.addEventListener("keydown", onKey);
    ref.current?.focus();
    return () => document.removeEventListener("keydown", onKey);
  }, [onClose]);
  return (
    <div className="modal-backdrop" role="presentation" onClick={onClose}>
      <div ref={ref} tabIndex={-1} className="modal" role="dialog" aria-modal="true" aria-label={label} onClick={(e) => e.stopPropagation()}>
        {children}
      </div>
    </div>
  );
}

export function AircraftPage() {
  const [rows, setRows] = useState<AircraftRow[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [nonces, setNonces] = useState<Record<string, number>>({});
  const [full, setFull] = useState<string | null>(null);
  const [confirm, setConfirm] = useState<AircraftRow | null>(null);
  const [rotating, setRotating] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const live = useLive();

  const load = useCallback(async () => {
    const r = await api.aircraft();
    if (r.ok && Array.isArray(r.data)) {
      setRows(r.data);
      setError(null);
    } else if (!r.ok) setError(r.error);
  }, []);

  useEffect(() => {
    void load();
    const t = window.setInterval(() => void load(), POLL_MS);
    return () => window.clearInterval(t);
  }, [load]);

  // The live stream updates status and last seen between polls.
  const liveById = useMemo(() => new Map((live.snapshot?.aircraft ?? []).map((a) => [a.id, a])), [live.snapshot]);

  async function rotate() {
    if (!confirm) return;
    setRotating(true);
    const r = await api.rotateCode(confirm.id);
    setRotating(false);
    if (r.ok) {
      setNonces((n) => ({ ...n, [confirm.id]: (n[confirm.id] ?? 0) + 1 }));
      setNotice(`New code for ${confirm.callsign}. Its pilots were signed out.`);
      void load();
    } else setNotice(`Could not rotate the code: ${r.error}`);
    setConfirm(null);
  }

  const fullRow = rows?.find((r) => r.id === full);

  return (
    <div className="page aircraft-page">
      <div className="page-head">
        <h1>Aircraft</h1>
        <p className="muted">A pilot scans an aircraft&apos;s QR code to pair a screen with it. Keep these codes private: they sign a pilot in.</p>
      </div>
      {notice && (
        <p className="note-ok" role="status" data-testid="aircraft-notice">
          {notice}
        </p>
      )}
      {error && !rows && (
        <p className="form-error" role="alert">
          Could not load the aircraft list: {error}
        </p>
      )}
      {rows && rows.length === 0 && <p className="muted">No pairable aircraft yet.</p>}
      <div className="aircraft-grid">
        {rows?.map((r) => {
          const lv = liveById.get(r.id);
          const status = lv && (lv.status === "idle" || lv.status === "paired" || lv.status === "flying") ? lv.status : r.status;
          const lastSeen = lv?.last_seen ?? r.last_seen;
          return (
            <article key={r.id} className="aircraft-card" data-testid="aircraft-card" data-aircraft-id={r.id} data-pairing-url={r.pairing_url ?? undefined}>
              <header>
                <div>
                  <h2>{r.callsign}</h2>
                  <span className="muted mono">{r.id}</span>
                </div>
                <span className={`chip kind-${r.kind}`}>{r.kind === "demo" ? "Demo" : "Unit"}</span>
              </header>
              <QrImage id={r.id} nonce={nonces[r.id] ?? 0} callsign={r.callsign} hidden={r.pairing_url === null} />
              <p className="kv">
                <span>Status</span>
                <strong className={`status ${status}`} data-testid="aircraft-status">
                  {status}
                </strong>
              </p>
              <p className="kv">
                <span>Last seen</span>
                <span>{fmtAgo(lastSeen)}</span>
              </p>
              <div className="row">
                <button type="button" className="btn" disabled={r.pairing_url === null} onClick={() => setFull(r.id)}>
                  <Maximize2 size={15} aria-hidden="true" /> Show full screen
                </button>
                <button type="button" className="btn" disabled={r.pairing_url === null} onClick={() => window.open(api.qrUrl(r.id), "_blank", "noopener")}>
                  <Printer size={15} aria-hidden="true" /> Print label
                </button>
                <button type="button" className="btn danger" onClick={() => setConfirm(r)}>
                  <RotateCw size={15} aria-hidden="true" /> Rotate code
                </button>
              </div>
            </article>
          );
        })}
      </div>

      {fullRow && (
        <Overlay label={`QR code for ${fullRow.callsign}`} onClose={() => setFull(null)}>
          <button type="button" className="icon-btn top-right" aria-label="Close" onClick={() => setFull(null)}>
            <X size={18} aria-hidden="true" />
          </button>
          <h2 className="center">{fullRow.callsign}</h2>
          <QrImage id={fullRow.id} nonce={nonces[fullRow.id] ?? 0} callsign={fullRow.callsign} big hidden={fullRow.pairing_url === null} />
          <p className="muted center">Scan with the pilot&apos;s phone. Press Esc to close.</p>
        </Overlay>
      )}
      {confirm && (
        <Overlay label="Rotate code" onClose={() => setConfirm(null)}>
          <h2>Rotate the code for {confirm.callsign}?</h2>
          <p>This signs out every pilot screen paired with this aircraft. The old QR code stops working.</p>
          <div className="modal-actions">
            <button type="button" className="btn" onClick={() => setConfirm(null)}>
              Cancel
            </button>
            <button type="button" className="btn danger" disabled={rotating} onClick={() => void rotate()}>
              {rotating ? "Rotating…" : "Rotate code"}
            </button>
          </div>
        </Overlay>
      )}
    </div>
  );
}
