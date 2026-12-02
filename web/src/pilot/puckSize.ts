/** Aircraft marker size by map zoom: the full size from zoom 12 in, shrinking linearly to 14 px at zoom 6 and out (not interactive, so no 24 px rule). */
export const PUCK_MIN_PX = 14;
export const PUCK_ZOOM_MIN = 6;
export const PUCK_ZOOM_MAX = 12;

/** Disc diameter in px at `zoom`, between PUCK_MIN_PX and `maxPx` (the design-unit size). */
export function puckDiameter(zoom: number, maxPx: number): number {
  const hi = Math.max(maxPx, PUCK_MIN_PX);
  const t = Math.min(1, Math.max(0, (zoom - PUCK_ZOOM_MIN) / (PUCK_ZOOM_MAX - PUCK_ZOOM_MIN)));
  return PUCK_MIN_PX + (hi - PUCK_MIN_PX) * t;
}
