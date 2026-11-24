"""B5 part 1: ``scenarios/demo_congestion.yaml`` loads and is labelled synthetic."""

from __future__ import annotations

from pathlib import Path

from aerolink.sim.scenarios import load_scenario

SCENARIO = Path(__file__).resolve().parents[1] / "scenarios" / "demo_congestion.yaml"


def test_the_scenario_loads_and_says_it_is_synthetic():
    sc = load_scenario(SCENARIO)
    assert sc.name == "demo_congestion" and sc.schedule and sc.duration_s == 7200
    assert sc.corridor_slowdowns
    assert "SYNTHETIC" in SCENARIO.read_text().splitlines()[0]
