/** `WS /ws/pilot`: `{type, payload}` messages; `snapshot` carries a `pilot-snapshot`, `heartbeat` is ignored. */
import { looksLikePilotSnapshot } from "../api/guards.ts";
import type { PilotSnapshot } from "../api/types.ts";
import { useReconnectingSocket, type Connection } from "../live/useReconnectingSocket.ts";

export function parsePilotMessage(raw: unknown): PilotSnapshot | null {
  if (typeof raw !== "object" || raw === null) return null;
  const m = raw as { type?: unknown; payload?: unknown };
  return m.type === "snapshot" && looksLikePilotSnapshot(m.payload) ? m.payload : null;
}

export function usePilotSocket(opts: { enabled: boolean; onSnapshot: (s: PilotSnapshot) => void; onUnauthorized: () => void }): Connection {
  return useReconnectingSocket<PilotSnapshot>({ path: "/ws/pilot", enabled: opts.enabled, parse: parsePilotMessage, onMessage: opts.onSnapshot, onUnauthorized: opts.onUnauthorized });
}
