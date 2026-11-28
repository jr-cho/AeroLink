import { describe, expect, it, vi } from "vitest";
import { failureText } from "./errors.ts";
import { agreeingOption, makeOption, OPT_AI, PATH_AI, twoOptions } from "../../tests/pilot-mock.ts";
import { corridorLevels } from "../map/network.ts";
import { currentSite, DEFAULT_HORIZON, destinationSites, etaShift, flownLabel, HORIZON_FIELD, inFlightHorizon, loadHorizon, nodeCoords, normalizeCode, optionKind, optionLines, resultSentences, saveHorizon, uuid, worstLevel } from "./helpers.ts";
import { isNightAt, resolveNight, sunElevationDeg } from "./night.ts";
import { checkAircraftUrl } from "./scan.ts";
import { parsePilotMessage } from "./usePilotSocket.ts";
import { NETWORK } from "../../tests/mock/backend.ts";
import type { NetworkCollection } from "../api/types.ts";
import pilotSnapshot from "../../../contracts/examples/pilot-snapshot/valid/flying.json";

const net = NETWORK as unknown as NetworkCollection;

describe("pairing helpers", () => {
  it("normalizeCode ignores case, spaces and dashes", () => {
    expect(normalizeCode(" good-code 01 ")).toBe("GOODCODE01");
  });
  it("uuid is a v4 uuid even without crypto.randomUUID", () => {
    expect(uuid()).toMatch(/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/);
    const orig = crypto.randomUUID;
    Object.defineProperty(crypto, "randomUUID", { value: undefined, configurable: true });
    try {
      expect(uuid()).toMatch(/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/);
    } finally {
      Object.defineProperty(crypto, "randomUUID", { value: orig, configurable: true });
    }
  });
  it("checkAircraftUrl accepts this site's device link with a code only", () => {
    const here = location.origin;
    expect(checkAircraftUrl(new URL(`${here}/device/demo-01?code=ABC`))).toBeNull();
    expect(checkAircraftUrl(new URL(`${here}/device/demo-01`))).toMatch(/no pairing code/);
    expect(checkAircraftUrl(new URL(`${here}/other?code=ABC`))).toMatch(/isn't for an AeroLink aircraft/);
    expect(checkAircraftUrl(new URL("https://elsewhere.example/device/demo-01?code=ABC"))).toMatch(/another site/);
  });
});

describe("network helpers", () => {
  it("lists only destination sites and finds the one the aircraft is at", () => {
    const sites = destinationSites(net);
    expect(sites.map((s) => s.id).sort()).toEqual(["ev-lal", "ev-orl", "ev-parramore", "ev-sef", "ev-suntrax", "ev-water-st"]);
    const lal = sites.find((s) => s.id === "ev-lal")!;
    expect(currentSite(sites, { lat: lal.lat + 0.001, lon: lal.lon })?.id).toBe("ev-lal");
    expect(currentSite(sites, { lat: 28.2, lon: -81.0 })).toBeNull();
    expect(currentSite(sites, null)).toBeNull();
  });
});

describe("route lines", () => {
  const coords = nodeCoords(net);
  it("draws an identity line plus one colored line per segment; the recommended one is heavier", () => {
    const [rec, short] = twoOptions();
    const a = optionLines(rec!, coords, { selected: false });
    const b = optionLines(short!, coords, { selected: false });
    expect(a).toHaveLength(1 + rec!.segments.length);
    expect(a[0]!.color).toBe("#1a73e8");
    expect(b[0]!.color).toBe("#8430ce");
    expect(a[0]!.width!).toBeGreaterThan(b[0]!.width!);
    expect(a.slice(1).every((l) => l.coordinates.length === 2)).toBe(true);
    expect(optionLines(rec!, coords, { selected: true })[0]!.width!).toBeGreaterThan(a[0]!.width!);
  });
  it("skips nodes the network does not know, and uses the segments it is given", () => {
    const o = { ...makeOption({ id: OPT_AI, path: ["ev-lal", "ev-orl"], recommended: true, shortest: false, travel_time_s: 1, penalty: 0, levels: ["low"], explanation: "" }), path: ["ev-lal", "nowhere"] };
    o.segments = [{ from: "ev-lal", to: "nowhere", enter_at: "2026-11-24T12:30:00Z", level: "low", expected_aircraft: 0 }];
    expect(optionLines(o, coords, { selected: true })).toEqual([]);
    const lines = optionLines(twoOptions()[0]!, coords, { selected: true, segments: [{ from: PATH_AI[0]!, to: PATH_AI[1]!, enter_at: "2026-11-24T12:30:00Z", level: "heavy", expected_aircraft: 3 }] });
    expect(lines.map((l) => l.color)).toEqual(["#1a73e8", "#d93025"]);
  });
  it("classifies options and the worst level", () => {
    const [rec, short, third] = twoOptions();
    expect([optionKind(rec!), optionKind(short!), optionKind(third!)]).toEqual(["recommended", "shortest", "other"]);
    expect(optionKind(agreeingOption()[0]!)).toBe("recommended");
    expect(worstLevel(short!.segments)).toBe("heavy");
    expect(worstLevel([])).toBe("low");
  });
});

describe("result wording", () => {
  const chosen = { is_recommended: true, is_shortest: false, predicted_arrival: "2026-11-24T12:49:10Z", actual_arrival: "2026-11-24T12:49:40Z", travel_time_s: 1500 };
  const alt = (role: "shortest" | "recommended" | "next_best", t = 1620) => ({ role, is_recommended: role === "recommended", is_shortest: role === "shortest", travel_time_s: t, simulated: true as const });
  it("names the alternative by role, follows the sign of the difference and always says simulated", () => {
    const faster = resultSentences({ chosen, alternative: alt("shortest"), difference_s: 120, alternative_reason: null })!;
    expect(faster.alternative).toBe("On the shortest route this flight would have taken 27 min (simulated).");
    expect(faster.difference).toBe("The route flown was 2 min faster than the shortest route (simulated comparison).");
    const slower = resultSentences({ chosen, alternative: alt("recommended", 1380), difference_s: -120, alternative_reason: null })!;
    expect(slower.alternative).toContain("On the AI-recommended route");
    expect(slower.difference).toBe("The route flown was 2 min slower than the AI-recommended route (simulated comparison).");
    const same = resultSentences({ chosen, alternative: alt("next_best", 1500), difference_s: 0, alternative_reason: null })!;
    expect(same.alternative).toContain("On the next-best route");
    expect(same.difference).toContain("same time");
    for (const s of [faster, slower, same]) expect(s.difference).toContain("simulated");
  });
  it("a next-best comparison never mentions the AI", () => {
    const s = resultSentences({ chosen: { ...chosen, is_shortest: true }, alternative: alt("next_best"), difference_s: 120, alternative_reason: null })!;
    expect(`${s.alternative} ${s.difference}`).not.toMatch(/AI/);
  });
  it("a switched flight compares against the original route, in whole minutes", () => {
    const orig = (t: number) => ({ role: "original" as const, is_recommended: false, is_shortest: false, travel_time_s: t, simulated: true as const });
    const saved = resultSentences({ chosen: { ...chosen, travel_time_s: 1500 }, alternative: orig(2460), difference_s: 960, alternative_reason: null })!;
    expect(saved.alternative).toBe("On your original route this flight would have taken 41 min (simulated).");
    expect(saved.difference).toBe("Switching saved about 16 min (simulated comparison).");
    expect(resultSentences({ chosen, alternative: orig(1260), difference_s: -240, alternative_reason: null })!.difference).toBe("Switching cost about 4 min (simulated comparison).");
    expect(resultSentences({ chosen, alternative: orig(1500), difference_s: 0, alternative_reason: null })!.difference).toBe("Switching made no difference (simulated comparison).");
    expect(resultSentences({ chosen, alternative: orig(1520), difference_s: 20, alternative_reason: null })!.difference).toBe("Switching made no difference (simulated comparison).");
    expect(flownLabel(chosen, "original")).toBe("Rerouted in flight");
  });
  it("returns null without an alternative", () => {
    expect(resultSentences({ chosen, alternative: null, alternative_reason: "no other option was offered", difference_s: null })).toBeNull();
  });
  it("flownLabel reads the two flags", () => {
    expect(flownLabel({ ...chosen, is_shortest: true })).toBe("Recommended (also the shortest path)");
    expect(flownLabel(chosen)).toBe("Recommended");
    expect(flownLabel({ ...chosen, is_recommended: false, is_shortest: true })).toBe("Shortest path");
  });
  it("etaShift is live minus predicted, null without a live ETA", () => {
    expect(etaShift({ predicted_eta: "2026-11-24T12:49:10Z", live_eta: "2026-11-24T12:49:40Z" })).toBe(30);
    expect(etaShift({ predicted_eta: "2026-11-24T12:49:10Z", live_eta: null })).toBeNull();
  });
});

describe("socket messages and errors", () => {
  it("unwraps the snapshot envelope and ignores heartbeats and unwrapped bodies", () => {
    expect(parsePilotMessage({ type: "snapshot", payload: pilotSnapshot })?.aircraft.id).toBe("demo-01");
    expect(parsePilotMessage({ type: "heartbeat", payload: { t: "x" } })).toBeNull();
    expect(parsePilotMessage(pilotSnapshot)).toBeNull();
    expect(parsePilotMessage({ type: "snapshot", payload: { nope: 1 } })).toBeNull();
    expect(parsePilotMessage(null)).toBeNull();
  });
  it("failureText maps the API codes to plain messages", () => {
    const f = (status: number, code?: string, error = "x") => ({ ok: false as const, status, kind: "http" as const, error, code });
    expect(failureText(f(409, "sim_unavailable"), "start")).toContain("still starting");
    expect(failureText(f(409, "already_flying"), "start")).toContain("already has a flight");
    expect(failureText(f(422, "route_not_flyable"), "start")).toContain("can't fly this route");
    expect(failureText(f(500), "get routes")).toContain("HTTP 500");
    expect(failureText({ ok: false, status: 0, kind: "network", error: "boom" }, "x")).toContain("Can't reach AeroLink");
    expect(failureText(f(422, undefined, "bad body"), "get routes")).toBe("Could not get routes: bad body");
  });
});

describe("night mode", () => {
  it("a chosen Day or Night wins over the clock", () => {
    expect(resolveNight("1", false)).toBe(true);
    expect(resolveNight("0", true)).toBe(false);
  });
  it("Auto (nothing stored) follows the sun", () => {
    expect(resolveNight(null, true)).toBe(true);
    expect(resolveNight(null, false)).toBe(false);
    expect(resolveNight("junk", true)).toBe(true);
  });
  it("over Central Florida it is night from sunset to sunrise", () => {
    const at = (iso: string) => isNightAt(Date.parse(iso));
    // 2 Dec 2026, Orlando: sunrise about 07:05, sunset about 17:30 local (EST, UTC-5)
    expect(at("2026-12-02T12:00:00-05:00")).toBe(false); // noon
    expect(at("2026-12-02T17:00:00-05:00")).toBe(false); // before sunset
    expect(at("2026-12-02T18:00:00-05:00")).toBe(true); // after sunset
    expect(at("2026-12-02T23:30:00-05:00")).toBe(true); // late evening
    expect(at("2026-12-03T06:30:00-05:00")).toBe(true); // before sunrise
    expect(at("2026-12-03T07:45:00-05:00")).toBe(false); // after sunrise
    // 21 Jun 2026: sunset about 20:25 local (EDT, UTC-4)
    expect(at("2026-06-21T20:00:00-04:00")).toBe(false);
    expect(at("2026-06-21T21:00:00-04:00")).toBe(true);
  });
  it("the sun is high at local noon and below the horizon at midnight", () => {
    expect(sunElevationDeg(Date.parse("2026-06-21T13:30:00-04:00"))).toBeGreaterThan(80);
    expect(sunElevationDeg(Date.parse("2026-12-02T00:00:00-05:00"))).toBeLessThan(-30);
  });
});

describe("traffic prediction horizon", () => {
  const edges = [{ edge: "ev-a->wp-b", now: "low", in_15_min: "moderate", in_30_min: "heavy" }] as const;
  it("maps each horizon to its traffic field and map colors", () => {
    expect(HORIZON_FIELD).toEqual({ 0: "now", 15: "in_15_min", 30: "in_30_min" });
    const level = (h: 0 | 15 | 30) => [...corridorLevels([...edges], HORIZON_FIELD[h]).values()][0];
    expect([level(0), level(15), level(30)]).toEqual(["low", "moderate", "heavy"]);
  });
  it("while flying the horizon nearest the time left is used (7.5 and 22.5 min are the boundaries)", () => {
    expect([0, 7.4, 7.5, 15, 22.4, 22.5, 60].map(inFlightHorizon)).toEqual([0, 0, 15, 15, 15, 30, 30]);
  });
  it("is remembered, defaults to 15 min, and works when storage throws", () => {
    localStorage.clear();
    expect(loadHorizon()).toBe(DEFAULT_HORIZON);
    expect(DEFAULT_HORIZON).toBe(15);
    saveHorizon(30);
    expect(loadHorizon()).toBe(30);
    localStorage.setItem("aerolink.pilot.horizon", "20");
    expect(loadHorizon()).toBe(15);
    const get = vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
      throw new Error("blocked");
    });
    const set = vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new Error("blocked");
    });
    expect(loadHorizon()).toBe(15);
    expect(() => saveHorizon(0)).not.toThrow();
    get.mockRestore();
    set.mockRestore();
  });
});
