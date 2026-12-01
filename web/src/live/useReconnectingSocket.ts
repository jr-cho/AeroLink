/** A WebSocket that reconnects with backoff. Shared by `/ws/live` (Ops) and `/ws/pilot` (EPIC-07). */
import { useEffect, useRef, useState } from "react";

export type Connection = "live" | "reconnecting" | "offline";

export interface SocketOptions<T> {
  /** Path such as "/ws/live". */
  path: string;
  enabled?: boolean;
  /** Return the parsed message, or null to ignore it. */
  parse: (raw: unknown) => T | null;
  onMessage: (msg: T) => void;
  /** The server refused the socket (close code 1008, 4401 or 4403): the session probably ended. */
  onUnauthorized?: () => void;
  /** For tests. */
  createSocket?: (url: string) => WebSocket;
}

export const BACKOFF_MS = [500, 1000, 2000, 4000, 8000];
/** After this many failures in a row the state becomes "offline" (it keeps retrying). */
export const OFFLINE_AFTER = 6;

export function wsUrl(path: string): string {
  return `${location.protocol === "https:" ? "wss" : "ws"}://${location.host}${path}`;
}

export function useReconnectingSocket<T>(opts: SocketOptions<T>): Connection {
  const [connection, setConnection] = useState<Connection>("reconnecting");
  const latest = useRef(opts);
  latest.current = opts;
  const { path, enabled = true } = opts;

  useEffect(() => {
    if (!enabled) return;
    let ws: WebSocket | null = null;
    let timer: number | undefined;
    let failures = 0;
    let stopped = false;

    const open = () => {
      const o = latest.current;
      try {
        ws = o.createSocket ? o.createSocket(wsUrl(path)) : new WebSocket(wsUrl(path));
      } catch {
        retry();
        return;
      }
      ws.onopen = () => {
        failures = 0;
        setConnection("live");
      };
      ws.onmessage = (ev) => {
        let raw: unknown;
        try {
          raw = JSON.parse(String(ev.data));
        } catch {
          return;
        }
        const msg = latest.current.parse(raw);
        if (msg !== null) latest.current.onMessage(msg);
      };
      ws.onclose = (ev) => {
        if (stopped) return;
        if (ev.code === 1008 || ev.code === 4401 || ev.code === 4403) latest.current.onUnauthorized?.();
        retry();
      };
      ws.onerror = () => {
        /* onclose follows */
      };
    };
    const retry = () => {
      failures += 1;
      setConnection(failures >= OFFLINE_AFTER || navigator.onLine === false ? "offline" : "reconnecting");
      timer = window.setTimeout(open, BACKOFF_MS[Math.min(failures - 1, BACKOFF_MS.length - 1)]);
    };

    open();
    return () => {
      stopped = true;
      window.clearTimeout(timer);
      if (ws) {
        ws.onclose = null;
        ws.close();
      }
    };
  }, [path, enabled]);

  return connection;
}
