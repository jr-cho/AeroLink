"""CI gate (EPIC-08 P2.3): the AI must be shown to beat shortest path on the SYNTHETIC demo scenario, and must not be
worse than B0 anywhere else.

* Demo (only when ``demo-route.json`` has a window; in the NO-WIN branch of the final round it has ``window_s: null``
  plus a ``reason`` and these demo-win tests skip with that reason): at the reference departure in ``eval-results/demo-route.json`` the AI engine (``aerolink-gbm`` plus the corridor
  speeds seen in the scripted traffic up to that time) recommends a different route than shortest path, and its flight
  takes at least ``MARGIN_S`` less (the flight is one aircraft through the simulator physics, see ``eval/demo.py``).
* Both routes fit one charge and the one-way demo flight (EPIC-04's ``fly_demo``) on each has 0 loss-of-separation
  steps against the scripted traffic.
* Control: with the method forced to ``shortest`` the same check fails.
* Every scenario: AI mean door-to-door is not worse than B0 by more than ``TOLERANCE_MEAN_S`` (0 s) and the p95 by more
  than ``TOLERANCE_P95`` (2%). Checked on the committed ``eval.json`` (all scenarios) and on fresh short runs.

``AEROLINK_GATE_METHOD=shortest uv run pytest tests/test_ai_demo_gate.py`` forces the control through the gate itself:
it must fail.
"""

import json
import os
from pathlib import Path

import pytest

from aerolink.eval import demo
from aerolink.eval.harness import run_config
from aerolink.forecast.gbm import GBMForecaster
from aerolink.network import Network
from aerolink.sim import load_scenario

BACKEND = Path(__file__).resolve().parents[1]
RESULTS = BACKEND / "eval-results"
NETWORK = BACKEND.parent / "airspace" / "central-fl-v1.geojson"
METHOD = os.environ.get("AEROLINK_GATE_METHOD", "ai")
NO_WIN_REASON = "No route advantage on the demo"
MARGIN_S = demo.MARGIN_S
TOLERANCE_MEAN_S = 0.0  # AI mean door-to-door may not exceed B0's (a float-noise allowance of 0.5 s is added below)
TOLERANCE_P95 = 0.02
FRESH_SCENARIOS = ("i4_corridor_rush", "fdot_high_peak")
FRESH_DURATION_S = 1500.0


@pytest.fixture(scope="module")
def route() -> dict:
    return json.loads((RESULTS / "demo-route.json").read_text())


@pytest.fixture(scope="module")
def net() -> Network:
    return Network.from_geojson(NETWORK)


@pytest.fixture(scope="module")
def world(net: Network, route: dict) -> demo.ScriptedWorld:
    return demo.record_scripted(net, load_scenario(BACKEND / "scenarios" / f"{route['scenario']}.yaml"))


def demo_check(net: Network, world: demo.ScriptedWorld, route: dict, method: str) -> demo.DemoSample:
    return demo.sample_demo(
        world,
        GBMForecaster.load(net),
        route["origin"],
        route["destination"],
        route["reference_departure_s"],
        method=method,
    )


def test_demo_ai_differs_from_shortest_and_its_flight_is_faster(net: Network, world: demo.ScriptedWorld, route: dict):
    if route["window_s"] is None:
        pytest.skip(NO_WIN_REASON)
    s = demo_check(net, world, route, METHOD)
    assert s.differs, "the AI recommends the shortest path"
    assert s.fits, "an offered option does not fit one charge"
    assert s.flyable
    assert s.ai_losses == 0 and s.shortest_losses == 0, "the one-way demo flight loses separation"
    assert s.shortest_time_s - s.ai_time_s >= MARGIN_S, (
        f"AI gain {s.shortest_time_s - s.ai_time_s:.0f} s < {MARGIN_S} s"
    )


def test_demo_matches_the_committed_demo_route(net: Network, world: demo.ScriptedWorld, route: dict):
    """The committed file is what a fresh run gives (the run is deterministic)."""
    s = demo_check(net, world, route, "ai")
    assert s.ai_path == route["ai_path"] and s.shortest_path == route["shortest_path"]
    assert s.ai_time_s == pytest.approx(route["ai_travel_time_s"], abs=0.1)
    assert s.shortest_time_s == pytest.approx(route["shortest_travel_time_s"], abs=0.1)
    if route["window_s"] is None:  # the NO-WIN branch: the file says so and says why
        assert route["reason"].startswith(NO_WIN_REASON)
        assert not s.differs
    else:
        lo, hi = route["window_s"]
        assert lo <= route["reference_departure_s"] <= hi
    assert route["origin"] in {"ev-lal", "ev-orl"} and route["demo_aircraft_id"].startswith("demo-")


def test_control_forced_to_shortest_fails_the_demo_check(net: Network, world: demo.ScriptedWorld, route: dict):
    s = demo_check(net, world, route, "shortest")
    assert not s.differs
    assert s.shortest_time_s - s.ai_time_s < MARGIN_S  # the gate's assertion would fail


def test_committed_eval_has_every_scenario_not_worse_than_b0():
    out = json.loads((RESULTS / "eval.json").read_text())
    names = {p.stem for p in (BACKEND / "scenarios").glob("*.yaml")}
    assert {s["scenario"] for s in out["scenarios"]} == names
    for s in out["scenarios"]:
        b, a = s["configs"]["B0"]["route_travel_time"], s["configs"]["AI"]["route_travel_time"]
        assert a["door_to_door_mean_s"] <= b["door_to_door_mean_s"] + TOLERANCE_MEAN_S + 0.5, s["scenario"]
        assert a["door_to_door_p95_s"] <= b["door_to_door_p95_s"] * (1 + TOLERANCE_P95) + 0.5, s["scenario"]
        assert s["repeatable"] is True


@pytest.mark.parametrize("name", FRESH_SCENARIOS)
def test_fresh_short_run_ai_is_not_worse_than_b0(net: Network, name: str):
    path = BACKEND / "scenarios" / f"{name}.yaml"
    sc = load_scenario(path).with_overrides(duration_s=FRESH_DURATION_S)
    import tempfile

    import yaml

    from aerolink.sim.scenarios import scenario_to_dict

    with tempfile.TemporaryDirectory() as d:
        short = Path(d) / f"{name}.yaml"
        short.write_text(yaml.safe_dump(scenario_to_dict(sc)))
        b = run_config(net, short, "B0", with_series=False)["metrics"]
        a = run_config(net, short, "AI", with_series=False)["metrics"]
    assert a.door_to_door_mean_s is not None and b.door_to_door_mean_s is not None
    assert a.door_to_door_mean_s <= b.door_to_door_mean_s + TOLERANCE_MEAN_S + 0.5
    assert a.door_to_door_p95_s <= b.door_to_door_p95_s * (1 + TOLERANCE_P95) + 0.5  # type: ignore[operator]
