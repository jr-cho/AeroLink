import { useEffect, useState } from "react";
import { api } from "../api/client.ts";
import type { Readyz } from "../api/types.ts";

/** Polls `GET /readyz` (the header's forecaster badge). null = unknown. */
export function useReadyz(enabled: boolean, everyMs = 30_000): Readyz | null {
  const [ready, setReady] = useState<Readyz | null>(null);
  useEffect(() => {
    if (!enabled) return;
    let stop = false;
    const load = async () => {
      const r = await api.readyz();
      if (!stop) setReady(r.ok && r.data && typeof r.data.forecaster === "string" ? r.data : null);
    };
    void load();
    const t = window.setInterval(() => void load(), everyMs);
    return () => {
      stop = true;
      window.clearInterval(t);
    };
  }, [enabled, everyMs]);
  return ready;
}
