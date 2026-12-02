import type { Result } from "../api/client.ts";

/** What to tell a pilot when `POST /api/pair` failed. */
export function pairErrorText(r: Extract<Result<unknown>, { ok: false }>): string {
  if (r.status === 401 || r.code === "invalid_code") return "This code is no longer valid: ask Ops for the current QR.";
  if (r.status === 429) return "Too many wrong attempts for this aircraft. Wait a minute, then try again.";
  if (r.status === 0) return "Can't reach AeroLink. Check your connection and try again.";
  return `Pairing failed (${r.error}). Try again, or ask Ops for help.`;
}
