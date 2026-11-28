import { AppShell } from "../layout/AppShell.tsx";
import { BrandMark } from "../layout/Brand.tsx";
import { Link, useLocation } from "../router.tsx";

/** Why a pilot was sent back here (`/?notice=<key>`); unknown keys show nothing. */
const NOTICES: Record<string, string> = {
  expired: "Your pilot session ended: it expired, or the aircraft's code was changed. Scan the QR code again, or ask Ops for the current one.",
};

export function Landing() {
  const { search } = useLocation();
  const notice = NOTICES[new URLSearchParams(search).get("notice") ?? ""];
  return (
    <AppShell>
      <div className="landing">
        {notice && (
          <p className="landing-notice" role="status" data-testid="landing-notice">
            {notice}
          </p>
        )}
        <section className="hero">
          <BrandMark size={52} />
          <h1>AeroLink</h1>
          <p className="hero-line">AI predicts air traffic and arrival times to recommend routes. Advisory only.</p>
        </section>
        <section className="entry-actions" aria-label="Ways in">
          <Link to="/pilot/pair" className="btn primary" data-testid="entry-pilot">
            Pilot: scan QR code
          </Link>
          <Link to="/login" className="btn" data-testid="entry-ops">
            Ops: log in
          </Link>
        </section>
      </div>
    </AppShell>
  );
}
