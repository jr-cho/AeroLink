"""B5 part 1: ``scenarios/demo_congestion.yaml`` loads and is labelled synthetic.

The en-route reroute proposal case that used to live here depended on the en-route suggestion machinery, which
EPIC-02 removed (PLAN-Simplify D3). The pre-departure gain gate is added by EPIC-08.
"""

from __future__ import annotations

from pathlib import Path

from aerolink.sim.scenarios import load_scenario

SCENARIO = Path(__file__).resolve().parents[1] / "scenarios" / "demo_congestion.yaml"


def test_the_scenario_loads_and_says_it_is_synthetic():
    sc = load_scenario(SCENARIO)
    assert (
        sc.name == "demo_congestion" and sc.schedule and sc.duration_s == 7200
    )  # EPIC-08: two hours, was one (see the scenario header)
    assert sc.corridor_slowdowns
    assert "SYNTHETIC" in SCENARIO.read_text().splitlines()[0]
