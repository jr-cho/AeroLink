import { describe, expect, it } from "vitest";
import { GUARDS_BY_MESSAGE, problems } from "./guards.ts";

// Every example the contracts ship (`contracts/examples/<message>/{valid,invalid}/*.json`).
const files = import.meta.glob("../../../contracts/examples/*/*/*.json", { eager: true, import: "default" }) as Record<string, unknown>;

const cases = Object.entries(files).map(([path, body]) => {
  const m = /examples\/([^/]+)\/(valid|invalid)\/([^/]+)\.json$/.exec(path)!;
  return { message: m[1]!, kind: m[2]!, name: m[3]!, body };
});

describe("contract examples vs the web guards", () => {
  it("finds the examples", () => {
    expect(cases.filter((c) => c.kind === "valid").length).toBeGreaterThanOrEqual(8);
    expect(new Set(cases.map((c) => c.message))).toEqual(new Set(Object.keys(GUARDS_BY_MESSAGE)));
  });

  for (const c of cases.filter((c) => c.kind === "valid")) {
    it(`valid ${c.message}/${c.name} passes`, () => {
      expect(GUARDS_BY_MESSAGE[c.message]!(c.body)).toEqual([]);
    });
  }
  for (const c of cases.filter((c) => c.kind === "invalid")) {
    it(`invalid ${c.message}/${c.name} fails`, () => {
      expect(GUARDS_BY_MESSAGE[c.message]!(c.body).length).toBeGreaterThan(0);
    });
  }

  it("a deliberately broken live snapshot fails with a useful message", () => {
    const ok = cases.find((c) => c.message === "live-snapshot" && c.name === "basic")!.body as { aircraft: Record<string, unknown>[] };
    const broken = structuredClone(ok);
    delete broken.aircraft[0]!.lat;
    broken.aircraft[1]!.status = "teleporting";
    const p = problems.liveSnapshot(broken);
    expect(p.some((s) => s.includes("aircraft[0].lat: missing"))).toBe(true);
    expect(p.some((s) => s.includes("aircraft[1].status"))).toBe(true);
  });

  it("checks the reroute offer as strictly as the schema", () => {
    const ok = cases.find((c) => c.message === "pilot-snapshot" && c.name === "flying-with-reroute-offer")!.body as { reroute_offer: Record<string, unknown> };
    const withOffer = (change: (o: Record<string, unknown>) => void) => {
      const x = structuredClone(ok);
      change(x.reroute_offer);
      return problems.pilotSnapshot(x);
    };
    expect(withOffer(() => {})).toEqual([]);
    expect(withOffer((o) => (o.saving_s = 0)).length).toBeGreaterThan(0);
    expect(withOffer((o) => (o.extra = 1)).length).toBeGreaterThan(0);
    expect(withOffer((o) => delete o.reason).length).toBeGreaterThan(0);
    expect(withOffer((o) => (o.path = ["ev-lal"])).length).toBeGreaterThan(0);
    const nulled = structuredClone(ok) as { reroute_offer: unknown };
    nulled.reroute_offer = null;
    expect(problems.pilotSnapshot(nulled)).toEqual([]);
  });
});
