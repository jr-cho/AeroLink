"""Characterization (EPIC-01). Pins behaviour that must survive simplification. Allowed to change only by EPIC-03
(one aircraft type and retrain) or EPIC-08 (λ/scoring) with old→new values recorded in the epic report.

Route ranking, AI engine: for the fixed snapshot in fixtures/planned_flights.json (planned flights taken from a
deterministic sim run, see _regenerate.py) the ranked option paths and their order are pinned; costs are compared to
the whole second only (golden/ai_ranking.json). The engine is the A2 configuration: aerolink-gbm ETAs, no extras.
"""

import pytest
from _support import PAIRS, ai_ranking, load_golden, load_network, load_snapshot

from aerolink.network import Network


@pytest.fixture(scope="module")
def net() -> Network:
    return load_network()


def test_snapshot_fixture_is_present():
    t_s, plans = load_snapshot()
    assert t_s == 1800.0
    assert len(plans) == 11  # was 10 before EPIC-03 (one aircraft type; the sim changed)
    assert all(p.eta_by_node and p.path[-1] == p.destination_node for p in plans)


@pytest.mark.parametrize("pair", PAIRS, ids=lambda p: f"{p[0]}>{p[1]}")
def test_ai_ranking_matches_golden(net: Network, pair: tuple[str, str]):
    t_s, plans = load_snapshot()
    golden = load_golden("ai_ranking.json")[f"{pair[0]}>{pair[1]}"]
    now = ai_ranking(net, plans, t_s, *pair)
    assert [o["path"] for o in now] == [o["path"] for o in golden]  # same paths in the same order
    for got, want in zip(now, golden, strict=True):
        assert got["total_s"] == pytest.approx(want["total_s"], abs=2)
        assert got["eta_s"] == pytest.approx(want["eta_s"], abs=2)


@pytest.mark.parametrize("pair", PAIRS, ids=lambda p: f"{p[0]}>{p[1]}")
def test_ai_ranking_is_deterministic_and_sorted_by_cost(net: Network, pair: tuple[str, str]):
    t_s, plans = load_snapshot()
    first = ai_ranking(net, plans, t_s, *pair)
    assert first == ai_ranking(net, plans, t_s, *pair)
    costs = [o["total_s"] for o in first]
    assert len(first) >= 2 and costs == sorted(costs)


@pytest.mark.parametrize("pair", PAIRS, ids=lambda p: f"{p[0]}>{p[1]}")
def test_ai_ranking_at_shipped_default_matches_golden(net: Network, pair: tuple[str, str]):
    """The production ranking: ``AeroLinkConfig()`` as shipped (lambda = 600 s), same snapshot (EPIC-08 A11)."""
    t_s, plans = load_snapshot()
    golden = load_golden("ai_ranking_default.json")[f"{pair[0]}>{pair[1]}"]
    now = ai_ranking(net, plans, t_s, *pair, mu_risk_s=None)
    assert [o["path"] for o in now] == [o["path"] for o in golden]
    for got, want in zip(now, golden, strict=True):
        assert got["total_s"] == pytest.approx(want["total_s"], abs=2)
        assert got["eta_s"] == pytest.approx(want["eta_s"], abs=2)
        assert got["risk"] == pytest.approx(want["risk"], abs=0.001)
