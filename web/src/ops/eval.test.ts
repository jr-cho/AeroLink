import { describe, expect, it } from "vitest";
import { isEval, problemsEval } from "../api/guards.ts";
import type { EvalBody } from "../api/types.ts";
import real from "../../tests/mock/eval.json";
import { evalHeadline } from "./panels.tsx";

const ev = real as unknown as EvalBody;

describe("eval.json (the /api/eval body)", () => {
  it("the real file passes the guard and has the expected top-level keys", () => {
    expect(problemsEval(real)).toEqual([]);
    expect(Object.keys(real).sort()).toEqual(["ai_forecaster", "controls", "demo", "generated_by", "lambda_s", "network", "scenarios", "schema", "summary", "synthetic"]);
  });
  it("the demo window is null and carries a reason (NO-WIN)", () => {
    expect(ev.demo.window_s).toBeNull();
    expect(ev.demo.reason).toMatch(/no window/);
  });
  it("headline: B0 and AI agree on door-to-door, AI has ETA, no recommendation differs", () => {
    const h = evalHeadline(ev);
    expect(h.b0.door).toBeCloseTo(h.ai.door!, 6);
    expect(h.b0.etaErr).toBeNull();
    expect(h.ai.etaErr).toBeGreaterThan(0);
    expect(h.ai.coverage).toBeGreaterThan(0);
    expect(h.ai.coverage).toBeLessThanOrEqual(1);
    expect(h.differs).toBe(0);
    expect(h.requests).toBeGreaterThan(0);
  });
  it("rejects the old assumed shape and broken bodies", () => {
    expect(isEval({ generated_for: "x", summary: { trips: 1 }, scenarios: [] })).toBe(false);
    expect(isEval(null)).toBe(false);
    const broken = structuredClone(ev);
    delete (broken.scenarios[0]!.configs as unknown as Record<string, unknown>).AI;
    expect(problemsEval(broken).some((s) => s.includes("scenarios[0].configs.AI"))).toBe(true);
    const noWindow = structuredClone(ev) as unknown as Record<string, Record<string, unknown>>;
    delete noWindow.demo!.window_s;
    expect(problemsEval(noWindow).length).toBeGreaterThan(0);
  });
});
