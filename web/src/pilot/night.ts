/** Night mode for the pilot screen. Auto (the default) follows the clock: night from sunset to sunrise over Central
 *  Florida, where the corridors are (user decision 2026-12-02). Day or Night chosen in Settings wins and is remembered
 *  per device (Settings: Auto / Day / Night). */
import { useCallback, useEffect, useState } from "react";

export const NIGHT_KEY = "aerolink.pilot.night";

/** Where Auto looks at the sun: the middle of the Central Florida corridor network. */
export const SUN_LAT = 28.3;
export const SUN_LON = -81.6;
/** The sun's upper edge is on the horizon (sunrise/sunset, with refraction) at this elevation. */
const SUNSET_ELEVATION_DEG = -0.833;
const AUTO_RECHECK_MS = 60_000;

/** The sun's elevation in degrees at `ms` (unix milliseconds) seen from (lat, lon). A low-precision solar position
 *  (about 0.1 degrees), plenty to tell day from night. */
export function sunElevationDeg(ms: number, lat = SUN_LAT, lon = SUN_LON): number {
  const rad = Math.PI / 180;
  const d = ms / 86_400_000 + 2440587.5 - 2451545.0; // days since J2000.0
  const g = (357.529 + 0.98560028 * d) * rad; // mean anomaly
  const q = 280.459 + 0.98564736 * d; // mean longitude, degrees
  const L = (q + 1.915 * Math.sin(g) + 0.02 * Math.sin(2 * g)) * rad; // ecliptic longitude
  const e = (23.439 - 0.00000036 * d) * rad; // obliquity
  const ra = Math.atan2(Math.cos(e) * Math.sin(L), Math.cos(L));
  const dec = Math.asin(Math.sin(e) * Math.sin(L));
  const gmstDeg = (18.697374558 + 24.06570982441908 * d) * 15;
  const ha = (gmstDeg + lon) * rad - ra; // local hour angle
  const phi = lat * rad;
  return Math.asin(Math.sin(phi) * Math.sin(dec) + Math.cos(phi) * Math.cos(dec) * Math.cos(ha)) / rad;
}

/** Night between sunset and sunrise. */
export function isNightAt(ms: number, lat = SUN_LAT, lon = SUN_LON): boolean {
  return sunElevationDeg(ms, lat, lon) < SUNSET_ELEVATION_DEG;
}

/** The stored choice wins ("1" night, "0" day); with none (Auto) the clock decides. */
export function resolveNight(stored: string | null, sunDown: boolean): boolean {
  if (stored === "1") return true;
  if (stored === "0") return false;
  return sunDown;
}

function readStored(): string | null {
  try {
    return localStorage.getItem(NIGHT_KEY);
  } catch {
    return null;
  }
}

export type Appearance = "auto" | "day" | "night";

/** The stored value of a mode: night "1", day "0", auto none (the key is removed). */
export function storedFor(mode: Appearance): string | null {
  return mode === "night" ? "1" : mode === "day" ? "0" : null;
}

export function modeOf(stored: string | null): Appearance {
  return stored === "1" ? "night" : stored === "0" ? "day" : "auto";
}

export function useNight(): { night: boolean; mode: Appearance; setMode: (m: Appearance) => void } {
  const [stored, setStored] = useState<string | null>(readStored);
  const [sunDown, setSunDown] = useState(() => isNightAt(Date.now()));

  // Auto re-checks the clock once a minute, so the screen turns to night at sunset and back at sunrise by itself.
  useEffect(() => {
    const id = setInterval(() => setSunDown(isNightAt(Date.now())), AUTO_RECHECK_MS);
    return () => clearInterval(id);
  }, []);

  const night = resolveNight(stored, sunDown);
  const setMode = useCallback((m: Appearance) => {
    const next = storedFor(m);
    setStored(next);
    try {
      if (next === null) localStorage.removeItem(NIGHT_KEY);
      else localStorage.setItem(NIGHT_KEY, next);
    } catch {
      /* private mode: the choice lasts for this visit only */
    }
  }, []);
  return { night, mode: modeOf(stored), setMode };
}
