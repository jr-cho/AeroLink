import type { Result } from "../api/client.ts";

export type Failure = Extract<Result<unknown>, { ok: false }>;

/** A signed-out or unpaired screen: the caller goes back to the landing page. */
export const isSessionLost = (r: Failure): boolean => r.status === 401 || r.status === 403;

/** An inline message for a failed pilot call. `what` finishes "Could not …". */
export function failureText(r: Failure, what: string): string {
  if (r.status === 0) return `Can't reach AeroLink. Check your connection, then try again.`;
  if (r.code === "sim_unavailable") return "The simulator is still starting or this aircraft is busy. Wait a few seconds, then try again.";
  if (r.code === "already_flying") return "This aircraft already has a flight in progress. End it first.";
  if (r.code === "route_not_flyable") return "The simulator can't fly this route. Choose another option.";
  if (r.code === "unknown_route") return "That route is no longer available. Request routes again.";
  if (r.code === "not_a_destination") return "That destination isn't available. Choose another site.";
  if (r.status >= 500) return `Could not ${what}: AeroLink had a problem (HTTP ${r.status}). Try again.`;
  return `Could not ${what}: ${r.error}`;
}
