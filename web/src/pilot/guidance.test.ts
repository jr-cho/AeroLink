import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { describe, expect, it } from "vitest";
import { NETWORK } from "../../tests/mock/backend.ts";
import { PATH_AI, twoOptions } from "../../tests/pilot-mock.ts";
import type { NetworkCollection } from "../api/types.ts";
import { indexNetwork } from "../map/network.ts";
import { AI_ERROR_S, BASELINE_ERROR_S } from "./aiFacts.ts";
import { angleDelta, bearingDeg, buildGuide, cardinalLong, cardinalShort, corridorHighways, fmtClockShort, fmtLegDistance, fmtTripNm, minutesUntil, parseShield, pathNodes, progress, turnKind } from "./guidance.ts";
import { favoriteSites, destinationSites, nodeCoords, optionLines, shortSiteName } from "./helpers.ts";
import { puckDiameter } from "./puckSize.ts";
import { modeOf, storedFor } from "./night.ts";
import { fmtTileTime } from "./PlanPanel.tsx";

const net = NETWORK as unknown as NetworkCollection;
const coords = nodeCoords(net);
const highways = corridorHighways(net);
const names = indexNetwork(net).names;

describe("AI sheet numbers", () => {
  it("are the rounded eta_overall_sim_held_out values in the eval file", () => {
    const f = JSON.parse(readFileSync(resolve(import.meta.dirname, "../../../backend/eval-results/aerolink-gbm.json"), "utf8")).eta_overall_sim_held_out;
    expect(AI_ERROR_S).toBe(Math.round(f.gbm_mean_error_s));
    expect(BASELINE_ERROR_S).toBe(Math.round(f.cv_mean_error_s));
  });
});

describe("bearings and turns", () => {
  it("angleDelta wraps to (-180, 180]", () => {
    expect(angleDelta(350, 10)).toBe(20);
    expect(angleDelta(10, 350)).toBe(-20);
    expect(angleDelta(0, 180)).toBe(180);
  });
  it("turnKind follows the 20 / 60 degree thresholds", () => {
    expect(turnKind(5)).toBe("straight");
    expect(turnKind(-19.9)).toBe("straight");
    expect(turnKind(20)).toBe("bear-right");
    expect(turnKind(-45)).toBe("bear-left");
    expect(turnKind(60)).toBe("turn-right");
    expect(turnKind(-100)).toBe("turn-left");
    expect(turnKind(170)).toBe("turn-right");
  });
  it("bearing and cardinal words", () => {
    expect(Math.round(bearingDeg({ lat: 0, lon: 0 }, { lat: 1, lon: 0 }))).toBe(0);
    expect(Math.round(bearingDeg({ lat: 0, lon: 0 }, { lat: 0, lon: 1 }))).toBe(90);
    expect(cardinalShort(44)).toBe("NE");
    expect(cardinalLong(268)).toBe("West");
    expect(cardinalShort(359)).toBe("N");
  });
});

describe("progress along a route", () => {
  const nodes = pathNodes(PATH_AI, coords);
  const at = (a: string, b: string, t: number) => {
    const p = coords.get(a)!;
    const q = coords.get(b)!;
    return { lon: p[0] + (q[0] - p[0]) * t, lat: p[1] + (q[1] - p[1]) * t };
  };
  it("finds the leg, the next waypoint and the remaining distance", () => {
    const p = progress(nodes, at("wp-lakeland", "wp-bartow", 0.5))!;
    expect(p.prev.id).toBe("wp-lakeland");
    expect(p.next.id).toBe("wp-bartow");
    expect(p.after?.id).toBe("wp-lake-wales");
    expect(p.toNextM).toBeGreaterThan(8000);
    expect(p.remainingM).toBeGreaterThan(p.toNextM);
    const later = progress(nodes, at("wp-lakeland", "wp-bartow", 0.9))!;
    expect(later.remainingM).toBeLessThan(p.remainingM);
  });
  it("standing on a waypoint counts as having passed it; the last leg arrives", () => {
    expect(progress(nodes, at("wp-lakeland", "wp-bartow", 1))!.next.id).toBe("wp-lake-wales");
    const last = progress(nodes, at("wp-orlando", "ev-orl", 0.5))!;
    expect(last.after).toBeNull();
    expect(last.bearingOut).toBeNull();
    expect(progress(nodes.slice(0, 1), { lat: 0, lon: 0 })).toBeNull();
  });
  it("buildGuide names the turn, the next corridor's shield, the area and the road under the aircraft", () => {
    const g = buildGuide(PATH_AI, coords, highways, names, at("wp-bartow", "wp-lake-wales", 0.5))!;
    expect(g.progress.next.id).toBe("wp-lake-wales");
    expect(g.nextHighway).toBe("US-27");
    expect(g.roadName).toMatch(/^SR-60 /);
    expect(g.direction).toBeTruthy();
    expect(g.area).toBe(names.get("wp-lake-wales"));
    expect(["straight", "bear-left", "bear-right", "turn-left", "turn-right"]).toContain(g.arrow);
    const end = buildGuide(PATH_AI, coords, highways, names, at("wp-orlando", "ev-orl", 0.5))!;
    expect(end.arrow).toBe("arrive");
    expect(end.word).toBe("Arriving");
    expect(end.nextHighway).toBeNull();
    expect(end.roadName).toBeNull(); // a connector has no highway
  });
});

describe("formatting", () => {
  it("distance to the next waypoint: NM from half a mile, feet to the nearest 100 below, Now under 100 ft", () => {
    expect(fmtLegDistance(1852 * 2.44)).toEqual({ value: "2.4", unit: "NM" });
    expect(fmtLegDistance(1852 * 14.6)).toEqual({ value: "15", unit: "NM" });
    expect(fmtLegDistance(1852 * 0.5)).toEqual({ value: "0.5", unit: "NM" });
    expect(fmtLegDistance(122)).toEqual({ value: "400", unit: "ft" });
    expect(fmtLegDistance(10)).toEqual({ value: "Now", unit: "" });
  });
  it("trip numbers", () => {
    expect(fmtTripNm(1852 * 9.94)).toBe("9.9");
    expect(fmtTripNm(1852 * 52.4)).toBe("52");
    expect(fmtClockShort("2026-11-24T16:25:00Z")).toMatch(/^\d{1,2}:\d{2}$/);
    expect(minutesUntil("2026-11-24T12:30:30Z", Date.parse("2026-11-24T12:00:00Z"))).toBe(31);
    expect(minutesUntil("2026-11-24T11:00:00Z", Date.parse("2026-11-24T12:00:00Z"))).toBe(0);
    expect(fmtTileTime(480)).toBe("8 min");
    expect(fmtTileTime(5700)).toBe("1h 35m");
  });
  it("shields: Interstate, US, state road and anything else", () => {
    expect(parseShield("I-4")).toEqual({ kind: "interstate", num: "4" });
    expect(parseShield("US-27")).toEqual({ kind: "us", num: "27" });
    expect(parseShield("SR-60")).toEqual({ kind: "sr", num: "60" });
    expect(parseShield("Skyway")).toEqual({ kind: "other", label: "Skyway" });
  });
  it("corridors carry their highway; connectors have none", () => {
    expect(highways.get("wp-kissimmee|wp-orlando")).toBe("I-4");
    expect(highways.get("ev-lal|wp-lakeland")).toBeUndefined();
  });
});

describe("Favorites and route lines", () => {
  const sites = destinationSites(net);
  const lal = sites.find((s) => s.id === "ev-lal")!;
  it("home first when it is not where the aircraft is, then the nearest others; never the current site", () => {
    const here = favoriteSites(sites, lal, "ev-lal", "ev-lal");
    expect(here.map((s) => s.id)).not.toContain("ev-lal");
    expect(here).toHaveLength(3);
    const away = favoriteSites(sites, { lat: 28.5, lon: -81.3 }, "ev-lal", "ev-orl");
    expect(away[0]!.id).toBe("ev-lal");
    expect(away.map((s) => s.id)).not.toContain("ev-orl");
  });
  it("route lines say whether they are the selected route and which option they are", () => {
    const [rec] = twoOptions();
    const lines = optionLines(rec!, coords, { selected: true });
    expect(lines[0]).toMatchObject({ role: "base", selected: true, kind: "recommended" });
    expect(lines.slice(1).every((l) => l.role === "seg" && l.selected)).toBe(true);
  });
});

describe("short site names", () => {
  it("cuts at the first parenthesis and drops a trailing Airport", () => {
    expect(shortSiteName("SunTrax (FDOT AAM test site)")).toBe("SunTrax");
    expect(shortSiteName("Orlando Executive Airport")).toBe("Orlando Executive");
    expect(shortSiteName("Water Street (Downtown Tampa)")).toBe("Water Street");
  });
});

describe("appearance storage", () => {
  it("Auto removes the key, Day is 0 and Night is 1", () => {
    expect(storedFor("auto")).toBeNull();
    expect(storedFor("day")).toBe("0");
    expect(storedFor("night")).toBe("1");
    expect(modeOf(null)).toBe("auto");
    expect(modeOf("0")).toBe("day");
    expect(modeOf("1")).toBe("night");
  });
});

describe("aircraft marker size by zoom", () => {
  it("is 14 px at zoom 6 and out, the full size at zoom 12 and in, linear between", () => {
    expect(puckDiameter(5, 38)).toBe(14);
    expect(puckDiameter(6, 38)).toBe(14);
    expect(puckDiameter(9, 38)).toBe(26);
    expect(puckDiameter(12, 38)).toBe(38);
    expect(puckDiameter(14, 38)).toBe(38);
    expect(puckDiameter(0, 38)).toBe(14);
  });
  it("never goes below 14 px even when the full size is smaller", () => {
    expect(puckDiameter(12, 10)).toBe(14);
  });
});
