"""Range rules (hardening phase C, findings H2/H3/M3): every accepted plan fits the battery."""

from __future__ import annotations

import numpy as np
import pytest
from conftest import make_network, site, wp
from test_sim_controller import make_controller, run_until

from aerolink.network import Network
from aerolink.sim import events as evlib
from aerolink.sim import pads as padlib
from aerolink.sim.controller import Controller
from aerolink.sim.fleet import choose_destination
from aerolink.sim.invariants import InvariantChecker
from aerolink.sim.reach import ROUTE_RETRY_S, fits, range_left_m
from aerolink.vehicle import VEHICLE

KM = 1000.0
RANGE_M = VEHICLE.range_m


def kinds(ctl: Controller, kind: str) -> list[dict]:
    return [e for e in ctl.world.events if e["kind"] == kind]


def checked(ctl: Controller) -> InvariantChecker:
    chk = InvariantChecker(ctl.network, ctl.cfg.dt_s)
    chk.check_step(ctl.world)
    return chk


def step_checked(ctl: Controller, chk: InvariantChecker, n: int) -> None:
    for _ in range(n):
        ctl.step()
        chk.check_step(ctl.world)


@pytest.fixture
def far_network() -> Network:
    """h1 --155km-- w1 --10km-- s ;  w1 --70km-- x --120km-- h2.

    From s, h1 is 165 km away (beyond one battery) while x is 80 km.
    """
    nodes = {
        "h1": site(28.0, -81.5, ["passenger"]),
        "w1": wp(28.5, -81.5),
        "s": site(28.6, -81.5, ["passenger"]),
        "x": site(29.0, -81.5, ["passenger"]),
        "h2": site(30.0, -81.5, ["passenger"]),
    }
    edges = [("h1", "w1", 155 * KM), ("w1", "s", 10 * KM), ("w1", "x", 70 * KM), ("x", "h2", 120 * KM)]
    return make_network(nodes, edges)


# ------------------------------------------------------------------ helpers
def test_range_left_and_fits(line_network: Network):
    ctl = make_controller(line_network, {"p1": "a"})
    ac = ctl.world.aircraft["p1"]
    ac.battery_soc = 0.5
    assert range_left_m(ac) == pytest.approx(0.5 * RANGE_M)
    assert fits(ac, 0.5 * RANGE_M)
    assert not fits(ac, 0.5 * RANGE_M + 1)


def test_route_distance_cached_and_bounded(far_network: Network):
    assert far_network.route_distance_m("s", "x") == pytest.approx(80 * KM)
    assert far_network.route_distance_m("s", "h1") is None  # 165 km > range
    assert far_network.route_distance_m("x", "x") == 0.0
    assert ("s", "h1") in far_network._distance_cache


# ------------------------------------------------------------------ departures
@pytest.mark.parametrize(("soc", "ok"), [(0.1, False), (0.2, True)])
def test_departure_needs_range(line_network: Network, soc: float, ok: bool):
    ctl = make_controller(line_network, {"p1": "a"})
    ac = ctl.world.aircraft["p1"]
    ac.battery_soc = soc  # a -> b is ~16.7 km; 0.1 leaves 16 km
    assert ctl.request_trip("p1", "b") is ok
    assert bool(kinds(ctl, evlib.ROUTE_UNAVAILABLE)) is not ok


def test_choose_destination_only_reachable():
    nodes = {
        "a": site(28.0, -81.5, ["passenger"]),
        "b": site(28.1, -81.5, ["passenger"]),
        "z": site(29.0, -81.5, ["passenger"]),  # isolated
    }
    net = make_network(nodes, [("a", "b", 11 * KM)])
    net.graph.add_node("z")
    ctl = make_controller(net, {"p1": "a"})
    ac = ctl.world.aircraft["p1"]
    ac.home_node = "z"  # unreachable home: the return-home draw falls through
    rng = np.random.default_rng(0)
    assert {choose_destination(net, ac, rng, return_home_probability=1.0) for _ in range(50)} == {"b"}
    ac.current_node = "z"
    assert choose_destination(net, ac, rng) is None


# ------------------------------------------------------------------ in flight
def _hold_at_b(line_network: Network) -> tuple[Controller, InvariantChecker]:
    ctl = make_controller(line_network, {"p1": "a"}, max_hold_s=10)
    padlib.occupy(ctl.world.pads["b"], "ghost")  # b's only pad is taken
    chk = checked(ctl)
    assert ctl.request_trip("p1", "b")
    run_until(ctl, lambda c: c.world.aircraft["p1"].status == "holding", check=lambda c: chk.check_step(c.world))
    return ctl, chk


def test_divert_out_of_range_keeps_holding_and_logs_once(line_network: Network):
    ctl, chk = _hold_at_b(line_network)
    ac = ctl.world.aircraft["p1"]
    # 600 m of battery: enough for the 500 m to b, not for the ~10 km to c.
    ac.battery_soc = (ac.remaining_route_m() + 100) / RANGE_M
    step_checked(ctl, chk, int(2 * ROUTE_RETRY_S))
    assert ac.status == "holding"
    assert len(kinds(ctl, evlib.DIVERSION_UNAVAILABLE)) == 1
    assert kinds(ctl, evlib.DIVERSION) == []
    padlib.release(ctl.world.pads["b"], "ghost")
    run_until(ctl, lambda c: c.world.aircraft["p1"].status == "parked", check=lambda c: chk.check_step(c.world))
    assert ac.current_node == "b" and ac.retry_at_s is None
    assert chk.ok, chk.violations


def test_divert_in_range_goes_to_c(line_network: Network):
    ctl, chk = _hold_at_b(line_network)
    run_until(ctl, lambda c: c.world.aircraft["p1"].status == "parked", check=lambda c: chk.check_step(c.world))
    assert ctl.world.aircraft["p1"].current_node == "c"
    assert chk.ok, chk.violations


def test_divert_from_first_leg_returns_to_origin():
    """Holding on a leg that starts at a site: turning back reaches that site, and
    sites are never transited, so the only diversion is to land there."""
    nodes = {
        "a": site(28.00, -81.50, ["passenger"]),
        "b": site(28.03, -81.50, ["passenger"]),
        "c": site(28.00, -81.45, ["passenger"], pads=2),
    }
    from aerolink.sim.physics import segment_length_m

    def d(u, v):
        return segment_length_m((nodes[u]["lon"], nodes[u]["lat"]), (nodes[v]["lon"], nodes[v]["lat"]))

    net = make_network(nodes, [("a", "b", d("a", "b")), ("a", "c", d("a", "c"))])
    ctl = make_controller(net, {"p1": "a"}, max_hold_s=10)
    padlib.occupy(ctl.world.pads["b"], "ghost")
    chk = checked(ctl)
    assert ctl.request_trip("p1", "b")
    run_until(ctl, lambda c: bool(kinds(c, evlib.ARRIVAL)), check=lambda c: chk.check_step(c.world))
    (div,) = kinds(ctl, evlib.DIVERSION)
    assert div["to_node"] == "a"
    assert ctl.world.aircraft["p1"].current_node == "a"
    assert chk.ok, chk.violations


# ------------------------------------------------------------------ remaining branches
def test_due_trip_waits_for_charge_when_a_full_battery_would_fit(line_network: Network):
    # Changed with the E1 reachability fix: destinations are chosen from what a *full* battery can fly, so a
    # low battery means "charge first" (one charge_wait, trip kept), no longer "rejected". A trip no full
    # battery can fly is still rejected: see test_due_trip_rejected_without_destination and test_e1_regressions.
    ctl = make_controller(line_network, {"p1": "a"})
    ac = ctl.world.aircraft["p1"]
    ac.battery_soc = 0.01  # 1.6 km: no site is that close
    ac.next_trip_s = 0.0
    ctl.step()
    ctl.step()
    assert kinds(ctl, evlib.TRIP_REJECTED) == [] and ac.status == "parked"
    (wait,) = kinds(ctl, evlib.CHARGE_WAIT)  # logged once, the trip stays due
    assert wait["destination"] in {"b", "c"}


def test_due_trip_rejected_without_destination():
    net = make_network({"a": site(28.0, -81.5, ["passenger"])}, [])
    ctl = make_controller(net, {"p1": "a"})
    ctl.world.aircraft["p1"].next_trip_s = 0.0
    ctl.step()
    assert [e["destination"] for e in kinds(ctl, evlib.TRIP_REJECTED)] == [None]
