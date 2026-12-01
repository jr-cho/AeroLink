/** A tiny pathname switch (D18): no router library. Caddy's SPA fallback serves every path here. */
import { useCallback, useSyncExternalStore, type AnchorHTMLAttributes, type MouseEvent, type ReactNode } from "react";

export type Route =
  | { name: "landing" }
  | { name: "login" }
  | { name: "ops" }
  | { name: "ops-aircraft" }
  | { name: "ops-demo" }
  | { name: "pilot" }
  | { name: "pilot-pair" }
  | { name: "device"; id: string }
  | { name: "not-found" };

export function matchRoute(pathname: string): Route {
  const p = pathname.length > 1 ? pathname.replace(/\/+$/, "") : pathname;
  if (p === "/" || p === "") return { name: "landing" };
  if (p === "/login") return { name: "login" };
  if (p === "/ops") return { name: "ops" };
  if (p === "/ops/aircraft") return { name: "ops-aircraft" };
  if (p === "/ops/demo") return { name: "ops-demo" };
  if (p === "/pilot") return { name: "pilot" };
  if (p === "/pilot/pair") return { name: "pilot-pair" };
  const m = /^\/device\/([^/]+)$/.exec(p);
  if (m) return { name: "device", id: decodeURIComponent(m[1]!) };
  return { name: "not-found" };
}

const NAV_EVENT = "aerolink:navigate";

export function navigate(to: string, opts: { replace?: boolean } = {}): void {
  if (opts.replace) history.replaceState(null, "", to);
  else history.pushState(null, "", to);
  window.dispatchEvent(new Event(NAV_EVENT));
}

function subscribe(cb: () => void): () => void {
  window.addEventListener("popstate", cb);
  window.addEventListener(NAV_EVENT, cb);
  return () => {
    window.removeEventListener("popstate", cb);
    window.removeEventListener(NAV_EVENT, cb);
  };
}
const snapshot = () => location.pathname + location.search;

/** Current location. `search` includes the leading "?" (or is empty). */
export function useLocation(): { pathname: string; search: string; route: Route } {
  const full = useSyncExternalStore(subscribe, snapshot, () => "/");
  const i = full.indexOf("?");
  const pathname = i < 0 ? full : full.slice(0, i);
  return { pathname, search: i < 0 ? "" : full.slice(i), route: matchRoute(pathname) };
}

/** A safe same-origin target from a `next` query value ("/ops" style paths only), else the fallback. */
export function safeNext(next: string | null, fallback = "/ops"): string {
  return next && next.startsWith("/") && !next.startsWith("//") && !next.startsWith("/\\") ? next : fallback;
}

export function Link({ to, onClick, children, ...rest }: { to: string; children: ReactNode } & Omit<AnchorHTMLAttributes<HTMLAnchorElement>, "href">) {
  const click = useCallback(
    (e: MouseEvent<HTMLAnchorElement>) => {
      onClick?.(e);
      if (e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
      e.preventDefault();
      navigate(to);
    },
    [to, onClick],
  );
  return (
    <a href={to} onClick={click} {...rest}>
      {children}
    </a>
  );
}
