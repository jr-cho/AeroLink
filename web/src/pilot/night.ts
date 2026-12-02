/** Night mode for the pilot screen: follows `prefers-color-scheme: dark` until the pilot chooses Day or Night in Settings, then is remembered per device (Settings: Auto / Day / Night). */
import { useCallback, useEffect, useState } from "react";

export const NIGHT_KEY = "aerolink.pilot.night";

/** The stored choice wins ("1" night, "0" day); with none the system preference decides. */
export function resolveNight(stored: string | null, prefersDark: boolean): boolean {
  if (stored === "1") return true;
  if (stored === "0") return false;
  return prefersDark;
}

function readStored(): string | null {
  try {
    return localStorage.getItem(NIGHT_KEY);
  } catch {
    return null;
  }
}

function systemDark(): boolean {
  try {
    return window.matchMedia("(prefers-color-scheme: dark)").matches;
  } catch {
    return false;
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
  const [dark, setDark] = useState(systemDark);

  useEffect(() => {
    let mq: MediaQueryList;
    try {
      mq = window.matchMedia("(prefers-color-scheme: dark)");
    } catch {
      return;
    }
    const on = () => setDark(mq.matches);
    mq.addEventListener("change", on);
    return () => mq.removeEventListener("change", on);
  }, []);

  const night = resolveNight(stored, dark);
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
