/** Small formatting helpers (ported from the old `shared/format.ts`; only what the new screens use). */

/** Whole minutes only (user decision 2026-12-02: seconds change too often and distract the pilot). */
export function fmtDuration(seconds: number): string {
  const m = Math.round(Math.max(0, seconds) / 60);
  return m < 1 ? "under 1 min" : `${m} min`;
}

/** Aviation units (user decision 2026-11-26): distance in nautical miles, speed in knots, altitude in feet.
 *  The backend stays SI (meters, m/s); every screen formats through these. */
export const M_PER_NM = 1852;
export function fmtNm(m: number): string {
  const nm = m / M_PER_NM;
  return `${nm < 10 ? nm.toFixed(1) : Math.round(nm)} NM`;
}
export function fmtKt(mps: number): string {
  return `${Math.round(mps * 1.943844)} kt`;
}
export function fmtFt(m: number): string {
  return `${Math.round((m * 3.28084) / 10) * 10} ft`;
}

/** Local clock time from an ISO string. */
export function fmtClock(t: string): string {
  const d = new Date(t);
  if (Number.isNaN(d.getTime())) return "unknown";
  return d.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
}

/** "5 s ago", "2 min ago" relative to `now` (ms). */
export function fmtAgo(t: string | null, now = Date.now()): string {
  if (!t) return "never";
  const s = Math.round((now - new Date(t).getTime()) / 1000);
  if (Number.isNaN(s)) return "unknown";
  if (s < 5) return "just now";
  if (s < 60) return `${s} s ago`;
  if (s < 3600) return `${Math.round(s / 60)} min ago`;
  return `${Math.round(s / 3600)} h ago`;
}

export function fmtPct(x: number): string {
  return `${Math.round(x * 100)}%`;
}

/** "ev-orl" with a name lookup falling back to the id. */
export function nodeLabel(id: string, names: ReadonlyMap<string, string>): string {
  return names.get(id) ?? id;
}
