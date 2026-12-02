"""Golden digests for the committed ``nominal_day`` scenario (hardening plan §3).

The digests pin the full simulator output (telemetry, events, truth) for seed 42:
``GOLDEN`` for the scenario as committed, ``GOLDEN_ALL_OFF`` with every E3.3
world toggle off (the E3.2 behaviour, which later E3.3 work must not change).
A behaviour-neutral change must leave it unchanged. A deliberate behaviour change
updates ``GOLDEN`` and says why in the commit message.
"""

from pathlib import Path

from aerolink.network import Network
from aerolink.sim import load_scenario, run_simulation
from aerolink.sim.scenarios import DEFAULT_NETWORK
from aerolink.sim.world_config import WorldToggles

SCENARIO = Path(__file__).resolve().parents[1] / "scenarios" / "nominal_day.yaml"

# History (newest last):
#   8e2a4dc4... E3.2 baseline (T0 split, world toggles not wired)
#   d2d39f89... hardening C: range rules (destinations, diversions, destination
#               changes and medical dispatch must fit the battery; findings H2/H3/M3)
#   2968f68d... hardening C9: stands (aircraft clear the pad 60 s after touchdown;
#               finding M5). With every stand count 0 the output is still d2d39f89
#               (tests/test_sim_stands.py).
#   f0495770... network fix: corridor polylines no longer overshoot their end
#               waypoint and double back (airspace.build_network.remove_backtracks;
#               5 edges, up to 6.8 km shorter). Stand count 0 gives 2d0a47b1.
#   3fe1a5f4... E3.3 T1: separation switched on in nominal_day.yaml. All
#               toggles off is still f0495770 (GOLDEN_ALL_OFF).
#   1f291935... E3.3 T3/T4: pad booking and arrival metering switched on in
#               nominal_day.yaml. All toggles off is still f0495770.
#   96fce3ab... E1: (1) the hand-off fixes (one reachability rule; passenger destinations limited to
#               those a full battery can fly, which changes the destination draws; parked aircraft charge;
#               a due trip waits to charge) and (2) departure events gain request_t, ground_delay_s,
#               predicted_arrival_s and predicted_window_s. With (2) removed the digest is 51284143...,
#               the output of the tree with only (1), so (2) is the whole of the later change.
#               All toggles off: 6bd2e819...
#   59a4f15a... EPIC-03 (PLAN-Simplify D7/D8/D16), regenerated once: one aircraft type (no medical fleet, dispatches or
#               incidents), no suggestion or destination-change behaviour, flat v5 telemetry records, and three idle
#               demo aircraft in nominal_day.yaml (their parked telemetry is part of the digest; without them it is
#               cba4ff16...). All toggles off: e722037e... (17ab10e4... without the demo aircraft).
GOLDEN = "59a4f15aee50c8abf364e30a596d430c1eb8eca0f6fe1b9e3c6068f6ce453192"
GOLDEN_ALL_OFF = "e722037ea021d358353ee01a6fc0b000616f9bc223708628cc77ca36a8039221"


def test_nominal_day_golden_digest():
    scenario = load_scenario(SCENARIO)
    result = run_simulation(Network.from_geojson(DEFAULT_NETWORK), scenario, seed=42)
    assert result.digest() == GOLDEN


def test_nominal_day_all_toggles_off_golden_digest():
    scenario = load_scenario(SCENARIO).with_overrides(world=WorldToggles())
    result = run_simulation(Network.from_geojson(DEFAULT_NETWORK), scenario, seed=42)
    assert result.digest() == GOLDEN_ALL_OFF
