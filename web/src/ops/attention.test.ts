import { describe, expect, it } from "vitest";
import type { FlightSummary, LiveAircraft, LiveSnapshot, TrafficEdge } from "../api/types.ts";
import { attentionItems, boardRows, hotspots, lateMinutes, remainingEdges } from "./attention.ts";

const T0 = "2026-11-24T12:30:00Z";
const at = (s: number) => new Date(new Date(T0).getTime() + s * 1000).toISOString();
const names = new Map([["A", "Alpha"], ["B", "Bravo"], ["C", "Charlie"], ["D", "Delta"]]);
const coords = new Map<string, [number, number]>([["A", [-82, 28]], ["B", [-81.5, 28]], ["C", [-81, 28]], ["D", [-80.5, 28]]]);

const ac = (over: Partial<LiveAircraft> = {}): LiveAircraft => ({ id: "x1", callsign: "ONE", kind: "demo", lat: 28, lon: -82, alt_m: 0, heading_deg: 0, ground_speed_mps: 0, status: "idle", last_seen: T0, ...over });
const fl = (over: Partial<FlightSummary> = {}): FlightSummary => ({
  id: "f1", aircraft_id: "x1", path: ["A", "B", "C", "D"], origin: "A", destination: "D",
  predicted_eta: at(600), predicted_p10: at(540), predicted_p90: at(720), live_eta: at(630), ...over,
});
const snap = (over: Partial<LiveSnapshot> = {}, edges: TrafficEdge[] = []): LiveSnapshot =>
  ({ schema_version: "5.0", server_time: T0, forecaster: "aerolink-gbm", degraded: false, sim: { scenario: "s", state: "running", sim_time_s: 0 }, aircraft: [ac()], flights: [fl()], traffic: { schema_version: "5.0", forecast_time: T0, edges }, flight_results: [], ...over }) as LiveSnapshot;
const edge = (e: string, now: TrafficEdge["now"], in_15_min: TrafficEdge["now"], in_30_min: TrafficEdge["now"]): TrafficEdge => ({ edge: e, now, in_15_min, in_30_min });

describe("running late", () => {
  it("fires only when live_eta is later than p90, with N = live_eta - predicted_eta in minutes", () => {
    expect(lateMinutes(fl())).toBeNull(); // inside the likely range
    expect(lateMinutes(fl({ live_eta: at(720) }))).toBeNull(); // exactly p90 is still on time
    expect(lateMinutes(fl({ live_eta: null }))).toBeNull();
    expect(lateMinutes(fl({ live_eta: at(600 + 7 * 60) }))).toBe(7);
    const items = attentionItems(snap({ flights: [fl({ live_eta: at(600 + 7 * 60) })] }), names, coords, 0);
    expect(items.map((i) => i.text)).toEqual(["ONE running late: +7 min"]);
    expect(items[0]!.aircraftId).toBe("x1");
  });
});

describe("no signal", () => {
  it("fires above 30 s, not at 30 s", () => {
    const old = (s: number) => snap({ aircraft: [ac({ last_seen: at(-s) })], flights: [] });
    expect(attentionItems(old(30), names, coords, 0)).toEqual([]);
    expect(attentionItems(old(45), names, coords, 0).map((i) => i.text)).toEqual(["ONE no signal for 45 s"]);
  });
});

describe("congestion ahead", () => {
  const heavy15 = [edge("B->C", "low", "heavy", "low")];
  it("names the corridor and the horizon, either edge direction, 15 before 30", () => {
    expect(attentionItems(snap({}, heavy15), names, coords, 0).map((i) => i.text)).toEqual(["ONE: heavy traffic predicted on Bravo to Charlie in 15 min"]);
    expect(attentionItems(snap({}, [edge("C->B", "low", "low", "heavy")]), names, coords, 0).map((i) => i.text)).toEqual(["ONE: heavy traffic predicted on Bravo to Charlie in 30 min"]);
    expect(attentionItems(snap({}, [edge("B->C", "heavy", "low", "low"), edge("B->C", "low", "moderate", "moderate")]), names, coords, 0)).toEqual([]); // heavy now only: not predicted
  });
  it("ignores corridors the flight already flew", () => {
    const flying = snap({ aircraft: [ac({ status: "flying", lon: -80.8 })] }, heavy15); // between C and D
    expect(attentionItems(flying, names, coords, 0)).toEqual([]);
    expect(remainingEdges(["A", "B", "C", "D"], ac({ status: "flying", lon: -80.8 }), coords)).toEqual([["C", "D"]]);
    const notYet = snap({ aircraft: [ac({ status: "flying", lon: -81.9 })] }, heavy15);
    expect(attentionItems(notYet, names, coords, 0)).toHaveLength(1);
  });
});

describe("demo flight failures", () => {
  it("shows the count, singular and plural, and nothing at 0", () => {
    expect(attentionItems(snap({ flights: [] }), names, coords, 0)).toEqual([]);
    expect(attentionItems(snap({ flights: [] }), names, coords, 2).map((i) => i.text)).toEqual(["2 demo flights failed to simulate"]);
    expect(attentionItems(snap({ flights: [] }), names, coords, 1)[0]!.text).toBe("1 demo flight failed to simulate");
    expect(attentionItems(snap({ flights: [] }), names, coords, 2)[0]!.aircraftId).toBeNull();
  });
});

describe("hotspots", () => {
  it("lists heavy corridors per horizon with the number of active flights using them; moderate only when none is heavy", () => {
    const s = snap({ flights: [fl(), fl({ id: "f2", path: ["B", "C"] })] }, [edge("B->C", "heavy", "moderate", "low"), edge("C->D", "moderate", "heavy", "low"), edge("A->B", "low", "low", "low")]);
    const h = hotspots(s);
    expect(h.now.map((x) => [x.from, x.to, x.level, x.flights])).toEqual([["B", "C", "heavy", 2]]);
    expect(h.in_15_min.map((x) => [x.from, x.to, x.level, x.flights])).toEqual([["C", "D", "heavy", 1]]);
    expect(h.in_30_min).toEqual([]);
    const only = hotspots(snap({}, [edge("A->B", "moderate", "low", "low"), edge("B->A", "low", "low", "low")]));
    expect(only.now.map((x) => x.level)).toEqual(["moderate"]);
  });
});

describe("flights board rows", () => {
  it("sorted by AI-predicted arrival, with names, status, late and worst congestion ahead", () => {
    const s = snap(
      { aircraft: [ac(), ac({ id: "x2", callsign: "TWO", status: "flying", lon: -81.9 })], flights: [fl({ id: "f1", predicted_eta: at(900), predicted_p90: at(1000), live_eta: at(960) }), fl({ id: "f2", aircraft_id: "x2", predicted_eta: at(300), predicted_p90: at(400), live_eta: at(700) })] },
      [edge("C->D", "low", "low", "heavy")],
    );
    const rows = boardRows(s, names, coords);
    expect(rows.map((r) => r.callsign)).toEqual(["TWO", "ONE"]);
    expect(rows[0]).toMatchObject({ origin: "Alpha", destination: "Delta", status: "Flying", late: 7, worst: "heavy" });
    expect(rows[1]).toMatchObject({ status: "Planned", late: null, worst: "heavy" });
    expect(boardRows(null, names, coords)).toEqual([]);
  });
});
