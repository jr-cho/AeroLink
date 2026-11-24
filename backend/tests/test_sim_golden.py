"""Golden digests of ``nominal_day`` at seed 42: ``GOLDEN`` as committed, ``GOLDEN_ALL_OFF`` with every world toggle off."""

from pathlib import Path

from aerolink.network import Network
from aerolink.sim import load_scenario, run_simulation
from aerolink.sim.scenarios import DEFAULT_NETWORK
from aerolink.sim.world_config import WorldToggles

SCENARIO = Path(__file__).resolve().parents[1] / "scenarios" / "nominal_day.yaml"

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
