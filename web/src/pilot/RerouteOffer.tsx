/** The "Faster route available" popup: shown while flying when the pilot snapshot carries a `reroute_offer`. Advisory: the pilot decides. */
import { Loader2, Route } from "lucide-react";
import { useState } from "react";
import { api } from "../api/client.ts";
import type { Flight, RerouteOffer as Offer } from "../api/types.ts";
import { failureText, isSessionLost } from "./errors.ts";

interface Props {
  offer: Offer;
  /** Switch worked: the flight, now on its new path. */
  onSwitched: (f: Flight) => void;
  /** The pilot kept the route, or the offer is no longer open: stop showing this offer. */
  onClosed: (why: "kept" | "expired") => void;
  onSessionLost: () => void;
}

export function RerouteOffer({ offer, onSwitched, onClosed, onSessionLost }: Props) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function sw() {
    setBusy(true);
    setError(null);
    const r = await api.reroute(offer.flight_id, offer.offer_id, "accept");
    if (r.ok) return onSwitched(r.data);
    setBusy(false);
    if (isSessionLost(r)) return onSessionLost();
    if (r.code === "offer_expired") return onClosed("expired");
    setError(failureText(r, "switch routes"));
  }

  function keep() {
    onClosed("kept");
    void api.reroute(offer.flight_id, offer.offer_id, "decline").then((r) => {
      if (!r.ok && isSessionLost(r)) onSessionLost();
    });
  }

  return (
    <section className="reroute-offer" role="alertdialog" aria-labelledby="reroute-title" aria-describedby="reroute-desc" data-testid="reroute-offer">
      <div className="ro-scroll">
        <h2 id="reroute-title">
          <Route aria-hidden="true" /> Faster route available
        </h2>
        <div id="reroute-desc">
          <p className="ro-explain" data-testid="reroute-explanation">
            {offer.explanation}
          </p>
          <p className="ro-reason muted" data-testid="reroute-reason">
            {offer.reason}
          </p>
        </div>
        {error && (
          <p className="form-error" role="alert" data-testid="reroute-error">
            {error}
          </p>
        )}
      </div>
      <div className="ro-actions">
        <button type="button" className="ro-btn ro-switch" onClick={() => void sw()} disabled={busy}>
          {busy ? <Loader2 className="spin" aria-hidden="true" data-testid="reroute-spinner" /> : null}
          Switch
        </button>
        <button type="button" className="ro-btn ro-keep" onClick={keep} disabled={busy}>
          Keep my route
        </button>
      </div>
      <p className="ro-advisory muted small">Advisory only. You decide.</p>
    </section>
  );
}
