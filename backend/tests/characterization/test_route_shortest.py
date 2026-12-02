"""Characterization (EPIC-01). Pins behaviour that must survive simplification. Allowed to change only by EPIC-03
(one aircraft type and retrain) or EPIC-08 (λ/scoring) with old→new values recorded in the epic report.

Route ranking, shortest-path baseline (B0): the same node lists and lengths for 3 fixed origin/destination pairs on
the committed network, each with at least 2 candidate routes. Golden: golden/shortest_paths.json.
"""

import pytest
from _support import PAIRS, load_golden, load_network, shortest_golden

from aerolink.network import Network


@pytest.fixture(scope="module")
def net() -> Network:
    return load_network()


def test_pairs_have_at_least_two_candidate_routes(net: Network):
    for a, b in PAIRS:
        assert len(net.shortest_paths(a, b, k=3)) >= 2


def test_shortest_paths_match_golden(net: Network):
    golden = load_golden("shortest_paths.json")
    now = shortest_golden(net)
    assert now.keys() == golden.keys()
    for key, routes in golden.items():
        assert [r["path"] for r in now[key]] == [r["path"] for r in routes], key  # same paths, same order
        for got, want in zip(now[key], routes, strict=True):
            assert got["length_m"] == pytest.approx(want["length_m"], abs=1.0), key


def test_routes_are_sorted_by_length(net: Network):
    for a, b in PAIRS:
        paths = net.shortest_paths(a, b, k=3)
        lengths = [net.route_length_m(p) for p in paths]
        assert lengths == sorted(lengths)
