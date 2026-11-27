"""A 120 s scenario with a fixed seed gives the same digest on two runs and a different one for another seed."""

import pytest
from _support import REPO, load_network

from aerolink.network import Network
from aerolink.sim import load_scenario, run_simulation


@pytest.fixture(scope="module")
def net() -> Network:
    return load_network()


def short_scenario():
    return load_scenario(REPO / "backend" / "scenarios" / "i4_peak.yaml").with_overrides(duration_s=120.0)


def test_same_seed_gives_identical_telemetry_hash(net: Network):
    a = run_simulation(net, short_scenario(), seed=43)
    b = run_simulation(net, short_scenario(), seed=43)
    assert a.telemetry, "the run must produce telemetry or the hash proves nothing"
    assert a.digest() == b.digest()


def test_a_different_seed_gives_a_different_hash(net: Network):
    a = run_simulation(net, short_scenario(), seed=43)
    b = run_simulation(net, short_scenario(), seed=44)
    assert a.digest() != b.digest()
