/** `WS /ws/live` (Ops): applies each snapshot, exposes `useLive()`. State: React context + `useReducer`. */
import { createContext, useContext, useMemo, useReducer, type ReactNode } from "react";
import { looksLikeLiveSnapshot } from "../api/guards.ts";
import type { LiveSnapshot } from "../api/types.ts";
import { useReconnectingSocket, type Connection } from "./useReconnectingSocket.ts";

export interface LiveState {
  connection: Connection;
  snapshot: LiveSnapshot | null;
  /** Number of snapshots applied (tests and "last update" displays). */
  count: number;
}
type Action = { type: "snapshot"; snapshot: LiveSnapshot } | { type: "reset" };

export const initialLive: LiveState = { connection: "reconnecting", snapshot: null, count: 0 };

export function liveReducer(s: LiveState, a: Action): LiveState {
  if (a.type === "snapshot") return { ...s, snapshot: a.snapshot, count: s.count + 1 };
  return { ...s, snapshot: null, count: 0 };
}

const Ctx = createContext<LiveState | null>(null);

export function LiveProvider({
  children,
  enabled = true,
  path = "/ws/live",
  onUnauthorized,
  createSocket,
}: {
  children: ReactNode;
  enabled?: boolean;
  path?: string;
  onUnauthorized?: () => void;
  createSocket?: (url: string) => WebSocket;
}) {
  const [state, dispatch] = useReducer(liveReducer, initialLive);
  const connection = useReconnectingSocket<LiveSnapshot>({
    path,
    enabled,
    // The real socket wraps messages: {type:"snapshot", payload} and {type:"heartbeat", payload:{t}} (ignored).
    parse: (raw) => {
      const m = raw as { type?: unknown; payload?: unknown } | null;
      return m && m.type === "snapshot" && looksLikeLiveSnapshot(m.payload) ? m.payload : null;
    },
    onMessage: (snapshot) => dispatch({ type: "snapshot", snapshot }),
    onUnauthorized,
    createSocket,
  });
  const value = useMemo<LiveState>(() => ({ ...state, connection: enabled ? connection : "offline" }), [state, connection, enabled]);
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

/** The latest live snapshot and the connection state. Outside a provider it reports "offline" with no data. */
export function useLive(): LiveState {
  return useContext(Ctx) ?? { connection: "offline", snapshot: null, count: 0 };
}

/** True when a `<LiveProvider>` is above (the header shows the connection pill only then). */
export function useHasLive(): boolean {
  return useContext(Ctx) !== null;
}
