"""The observed corridor speed (EPIC-08 P2.2): built from telemetry only, never from the future."""

import math

import numpy as np
import pytest

from aerolink.forecast.features import (
    ETA_FEATURES,
    TrafficObservation,
    TrafficObserver,
    build_observation,
    eta_query_row,
)
from aerolink.network import Network
from aerolink.vehicle import VEHICLE


def fixes(net: Network, edge_id: str, n: int, speed: float, t0: float = 0.0):
    """n telemetry fixes of one aircraft cruising along the middle of an edge (on its polyline) at ``speed``."""
    edge = next(e for e in net.edges.values() if e.edge_id == edge_id)
    pts = np.array(edge.geometry)  # (lon, lat)
    seg = np.hypot(*np.diff(pts, axis=0).T)
    cum = np.r_[0.0, np.cumsum(seg)]
    alt = edge.band_floor_ft * 0.3048 + 20.0
    out = []
    for i in range(n):
        d = (0.3 + 0.4 * i / max(1, n - 1)) * cum[-1]  # between 30% and 70% of the edge, away from its ends
        lon, lat = np.interp(d, cum, pts[:, 0]), np.interp(d, cum, pts[:, 1])
        out.append((t0 + 5.0 * i, "ac-1", float(lat), float(lon), alt, speed))
    return out


EDGE = "wp-i4-us27__wp-kissimmee"


def test_slow_aircraft_show_up_as_a_ratio(fl_network: Network):
    obs = TrafficObserver(fl_network)
    cruise = VEHICLE.cruise_speed_mps
    for f in fixes(fl_network, EDGE, 20, 0.4 * cruise):
        obs.add(*f)
    o = obs.observe(100.0)
    assert o.edge_ratio[EDGE] == pytest.approx(0.4, abs=0.01)
    assert o.edge_samples[EDGE] == 20


def test_fixes_on_the_ground_or_near_an_end_node_are_ignored(fl_network: Network):
    obs = TrafficObserver(fl_network)
    edge = next(e for e in fl_network.edges.values() if e.edge_id == EDGE)
    (lon0, lat0) = edge.geometry[0]
    for i in range(10):
        obs.add(5.0 * i, "a", lat0, lon0, 800.0, 10.0)  # at the end node
        obs.add(5.0 * i, "b", lat0 + 0.05, lon0, 0.0, 10.0)  # on the ground
    assert obs.observe(100.0).edge_ratio == {}


def test_observation_never_uses_records_after_its_time(fl_network: Network):
    cruise = VEHICLE.cruise_speed_mps
    early, late = fixes(fl_network, EDGE, 30, 0.4 * cruise), fixes(fl_network, EDGE, 30, cruise, t0=200.0)
    only_early = TrafficObserver(fl_network)
    for f in early:
        only_early.add(*f)
    both = TrafficObserver(fl_network)
    for f in early + late:  # the late records are known to this observer, but must not count at t = 150
        both.add(*f)
    assert both.observe(150.0) == only_early.observe(150.0)
    assert both.observe(150.0).edge_ratio[EDGE] == pytest.approx(0.4, abs=0.01)
    assert both.observe(460.0).edge_ratio[EDGE] > 0.9  # the window has moved on to the fast aircraft


def test_old_fixes_leave_the_window(fl_network: Network):
    obs = TrafficObserver(fl_network)
    for f in fixes(fl_network, EDGE, 20, 20.0):
        obs.add(*f)
    assert EDGE in obs.observe(100.0).edge_ratio
    assert EDGE not in obs.observe(100.0 + obs.window_s + 1.0).edge_ratio


def test_path_features_and_the_eta_row(fl_network: Network):
    obs = TrafficObserver(fl_network)
    for f in fixes(fl_network, EDGE, 20, 0.4 * VEHICLE.cruise_speed_mps):
        obs.add(*f)
    o = obs.observe(100.0)
    path = ["wp-i4-us27", "wp-kissimmee"]
    extra, slowest, n = o.path_features(fl_network, path)
    length = next(e.length_m for e in fl_network.edges.values() if e.edge_id == EDGE)
    assert n == 1 and slowest == pytest.approx(0.4, abs=0.01)
    assert extra == pytest.approx(length / VEHICLE.cruise_speed_mps * 1.5, rel=0.03)
    # no observation, or none on the path: NaN
    assert all(math.isnan(x) for x in TrafficObservation(0.0).path_features(fl_network, path)[:2])
    row, _ = eta_query_row(fl_network, path, 8.0, 0.0)
    assert all(math.isnan(row[ETA_FEATURES.index(k)]) for k in ("obs_extra_frac", "obs_min_ratio", "obs_edges"))
    row, _ = eta_query_row(fl_network, path, 8.0, 0.0, observed=o)
    assert row[ETA_FEATURES.index("obs_extra_frac")] > 0.5 and row[ETA_FEATURES.index("obs_edges")] == 1.0


def test_the_committed_model_reads_a_slow_corridor_as_a_later_eta(fl_network: Network):
    from aerolink.forecast.gbm import GBMForecaster

    f = GBMForecaster.load(fl_network)
    path = fl_network.shortest_paths("ev-lal", "ev-orl", k=1)[0]
    obs = TrafficObserver(fl_network)
    for a, b in zip(path, path[1:], strict=False):
        eid = fl_network.edge_between(a, b).edge_id
        for rec in fixes(fl_network, eid, 20, 0.4 * VEHICLE.cruise_speed_mps):
            obs.add(*rec)
    o = obs.observe(100.0)
    f.local_hour = 8.0
    f.traffic_ahead = 0.0
    f.observed = None
    base = f.predict_eta(path, 0.0).etas[-1].eta_p50
    f.observed = o
    slowed = f.predict_eta(path, 0.0).etas[-1].eta_p50
    assert slowed > base + 300.0
    assert np.isfinite(slowed)


def test_public_builder_matches_the_observer_and_ignores_the_future(fl_network: Network):
    cruise = VEHICLE.cruise_speed_mps
    fx = fixes(fl_network, EDGE, 30, 0.4 * cruise) + fixes(fl_network, EDGE, 30, cruise, t0=200.0)
    tracks = {"ac-1": [(t, lat, lon, alt, v) for t, _, lat, lon, alt, v in fx]}
    obs = TrafficObserver(fl_network)
    for f in fx:
        obs.add(*f)
    assert build_observation(fl_network, tracks, 150.0) == obs.observe(150.0)
    assert build_observation(fl_network, tracks, 150.0).edge_ratio[EDGE] == pytest.approx(0.4, abs=0.01)
    assert build_observation(fl_network, {}, 150.0).edge_ratio == {}
