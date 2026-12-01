import { Loader2 } from "lucide-react";
import { useEffect, useState, type FormEvent } from "react";
import { useOpsSession } from "../auth/OpsSession.tsx";
import { AppShell } from "../layout/AppShell.tsx";
import { BrandMark } from "../layout/Brand.tsx";
import { navigate, safeNext, useLocation } from "../router.tsx";

export function Login() {
  const { state, login } = useOpsSession();
  const { search } = useLocation();
  const next = safeNext(new URLSearchParams(search).get("next"));
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (state.status === "authed") navigate(next, { replace: true });
  }, [state.status, next]);

  async function submit(e: FormEvent) {
    e.preventDefault();
    if (busy) return;
    if (!username.trim() || !password) {
      setError("Enter your username and password.");
      return;
    }
    setBusy(true);
    setError(null);
    const r = await login(username.trim(), password);
    setBusy(false);
    if (r.ok) {
      setPassword("");
      navigate(next, { replace: true });
    } else if (r.status === 401) setError("Wrong username or password");
    else if (r.status === 429) setError("Too many attempts, wait a minute");
    else setError(r.kind === "network" ? "Cannot reach the server. Check your connection." : "Login failed. Try again.");
  }

  return (
    <AppShell>
      <div className="login-wrap">
        <form className="login-card" onSubmit={(e) => void submit(e)} noValidate>
          <BrandMark size={40} />
          <h1>AeroLink Ops</h1>
          <p className="muted">Log in to monitor traffic and aircraft.</p>
          <label>
            Username
            <input name="username" autoComplete="username" autoCapitalize="none" spellCheck={false} value={username} onChange={(e) => setUsername(e.target.value)} autoFocus />
          </label>
          <label>
            Password
            <input name="password" type="password" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} />
          </label>
          {error && (
            <p className="form-error" role="alert" data-testid="login-error">
              {error}
            </p>
          )}
          <button type="submit" className="btn primary wide" disabled={busy}>
            {busy ? <Loader2 size={16} className="spin" aria-hidden="true" /> : null}
            {busy ? "Logging in…" : "Log in"}
          </button>
        </form>
      </div>
    </AppShell>
  );
}
