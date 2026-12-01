/** The Ops session: `GET /api/auth/me`, login, logout and the disclaimer acknowledgement. */
import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import { api, type Result } from "../api/client.ts";
import type { OpsMe } from "../api/types.ts";

export type OpsSessionState = { status: "loading" } | { status: "anon" } | { status: "authed"; me: OpsMe };

interface OpsSessionCtx {
  state: OpsSessionState;
  login: (username: string, password: string) => Promise<Result<OpsMe>>;
  logout: () => Promise<void>;
  acknowledge: (version: string) => Promise<{ ok: boolean; error?: string }>;
  /** Re-read `/api/auth/me` (after a 401 elsewhere). */
  refresh: () => Promise<void>;
}

const Ctx = createContext<OpsSessionCtx | null>(null);

export function OpsSessionProvider({ children }: { children: ReactNode }) {
  const [state, setState] = useState<OpsSessionState>({ status: "loading" });

  const refresh = useCallback(async () => {
    const r = await api.me();
    setState(r.ok && r.data && typeof r.data.username === "string" ? { status: "authed", me: r.data } : { status: "anon" });
  }, []);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  const login = useCallback(async (username: string, password: string) => {
    const r = await api.login(username, password);
    if (r.ok) {
      // /login answers with the user; ask /me for the acknowledgement state so both agree.
      const me = await api.me();
      setState({ status: "authed", me: me.ok ? me.data : r.data });
    }
    return r;
  }, []);

  const logout = useCallback(async () => {
    await api.logout();
    setState({ status: "anon" });
  }, []);

  const acknowledge = useCallback(async (version: string) => {
    const r = await api.ack(version);
    if (!r.ok) return { ok: false, error: r.status === 401 ? "Your session has ended. Log in again." : r.error };
    setState((s) => (s.status === "authed" ? { status: "authed", me: { ...s.me, disclaimer_ack_version: version } } : s));
    return { ok: true };
  }, []);

  const value = useMemo(() => ({ state, login, logout, acknowledge, refresh }), [state, login, logout, acknowledge, refresh]);
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

export function useOpsSession(): OpsSessionCtx {
  const v = useContext(Ctx);
  if (!v) throw new Error("useOpsSession needs an <OpsSessionProvider>");
  return v;
}
