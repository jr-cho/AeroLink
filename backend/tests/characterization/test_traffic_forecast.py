"""Characterization (EPIC-01). Pins behaviour that must survive simplification. Allowed to change only by EPIC-03
(one aircraft type and retrain) or EPIC-08 (λ/scoring) with old→new values recorded in the epic report.

Traffic forecast: aerolink.traffic.forecast_traffic on the planned-flight fixture. Per-node, per-minute levels (p50 and
p90) are pinned for every bin that is not low in both (golden/traffic_levels.json); all other bins are low.
"""

import pytest
from _support import capacities, forecast_for, load_golden, load_network, load_snapshot, traffic_levels

from aerolink.network import Network
from aerolink.traffic import forecast_traffic

WINDOW_BEFORE_S, WINDOW_AFTER_S = 600.0, 2400.0


@pytest.fixture(scope="module")
def net() -> Network:
    return load_network()


def test_levels_match_golden(net: Network):
    t_s, plans = load_snapshot()
    now = traffic_levels(forecast_for(plans, net), t_s - WINDOW_BEFORE_S, t_s + WINDOW_AFTER_S)
    assert now == load_golden("traffic_levels.json")


def test_some_node_is_busy_and_an_unused_node_is_low(net: Network):
    t_s, plans = load_snapshot()
    levels = traffic_levels(forecast_for(plans, net), t_s - WINDOW_BEFORE_S, t_s + WINDOW_AFTER_S)
    assert any("heavy" in v for per_node in levels.values() for v in per_node.values())
    assert "ev-parramore" not in levels


def test_no_planned_flights_means_low_everywhere(net: Network):
    forecast = forecast_traffic([], capacities(net))
    assert all(forecast.level_at(n, 1800.0, q) == "low" for n in forecast.bins for q in ("p50", "p90"))
