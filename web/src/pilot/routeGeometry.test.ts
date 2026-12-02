import { describe, expect, it } from "vitest";
import type { NetworkCollection, RouteOption } from "../api/types.ts";
import { edgeGeometry, nodeCoords, optionLines, pathLine } from "./helpers.ts";

// A curved corridor A to B (bends through two interior vertices) and a straight connector B to C.
const net = {
  type: "FeatureCollection",
  features: [
    { type: "Feature", geometry: { type: "Point", coordinates: [0, 0] }, properties: { id: "A", kind: "node" } },
    { type: "Feature", geometry: { type: "Point", coordinates: [1, 1] }, properties: { id: "B", kind: "node" } },
    { type: "Feature", geometry: { type: "Point", coordinates: [2, 1] }, properties: { id: "C", kind: "node" } },
    { type: "Feature", geometry: { type: "LineString", coordinates: [[0, 0], [0, 0.6], [0.4, 1], [1, 1]] }, properties: { id: "A-B", kind: "corridor", from: "A", to: "B" } },
    { type: "Feature", geometry: { type: "LineString", coordinates: [[1, 1], [2, 1]] }, properties: { id: "B-C", kind: "connector", from: "B", to: "C" } },
  ],
} as unknown as NetworkCollection;

const coords = nodeCoords(net);
const edges = edgeGeometry(net);

describe("route lines follow the corridor geometry, not straight node-to-node lines", () => {
  it("includes a curved corridor's interior vertices, in order", () => {
    expect(pathLine(["A", "B", "C"], coords, edges)).toEqual([[0, 0], [0, 0.6], [0.4, 1], [1, 1], [2, 1]]);
  });

  it("reverses the geometry when the path runs the other way", () => {
    expect(pathLine(["C", "B", "A"], coords, edges)).toEqual([[2, 1], [1, 1], [0.4, 1], [0, 0.6], [0, 0]]);
  });

  it("falls back to a straight leg only when no edge exists", () => {
    expect(pathLine(["A", "C"], coords, edges)).toEqual([[0, 0], [2, 1]]);
  });

  it("draws the option's base line and its congestion segments along the curve", () => {
    const option = { option_id: "o1", is_recommended: true, is_shortest: true, path: ["A", "B"], segments: [{ from: "A", to: "B", enter_at: "", level: "heavy", expected_aircraft: 1 }] } as unknown as RouteOption;
    const lines = optionLines(option, coords, { selected: true, edges });
    expect(lines.find((l) => l.role === "base")!.coordinates).toContainEqual([0.4, 1]);
    expect(lines.find((l) => l.role === "seg")!.coordinates).toContainEqual([0, 0.6]);
  });
});
