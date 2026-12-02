/** Fetches the advisory texts once from `GET /api/disclaimer` and keeps them fresh (W2). Never hard-code the paragraphs. */
import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import { api } from "../api/client.ts";
import type { Disclaimer } from "../api/types.ts";
import { BANNER_FALLBACK } from "./fallback.ts";

interface DisclaimerCtx {
  /** null until the API has answered (or when it is down). */
  disclaimer: Disclaimer | null;
  /** The persistent one-line banner: the API's, else the built-in fallback. */
  banner: string;
  failed: boolean;
  refresh: () => Promise<void>;
}

const Ctx = createContext<DisclaimerCtx>({ disclaimer: null, banner: BANNER_FALLBACK, failed: false, refresh: async () => {} });

const REFRESH_MS = 5 * 60_000;

export function DisclaimerProvider({ children }: { children: ReactNode }) {
  const [disclaimer, setDisclaimer] = useState<Disclaimer | null>(null);
  const [failed, setFailed] = useState(false);

  const refresh = useCallback(async () => {
    const r = await api.disclaimer();
    if (r.ok && r.data && typeof r.data.version === "string") {
      setDisclaimer(r.data);
      setFailed(false);
    } else {
      setFailed(true);
    }
  }, []);

  useEffect(() => {
    void refresh();
    const timer = window.setInterval(() => void refresh(), REFRESH_MS);
    const onVisible = () => {
      if (document.visibilityState === "visible") void refresh();
    };
    document.addEventListener("visibilitychange", onVisible);
    return () => {
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", onVisible);
    };
  }, [refresh]);

  const value = useMemo<DisclaimerCtx>(() => ({ disclaimer, banner: disclaimer?.banner || BANNER_FALLBACK, failed, refresh }), [disclaimer, failed, refresh]);
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

export const useDisclaimer = () => useContext(Ctx);
