"""Behavioural tests for the controller on small synthetic networks."""

from datetime import UTC, datetime

import numpy as np
import pytest

from aerolink.network import Network
from aerolink.sim import pads as padlib
from aerolink.sim.clock import SimClock
from aerolink.sim.controller import Controller, ControllerConfig, ShortestPathAdvisor
from aerolink.sim.demand import DemandConfig
from aerolink.sim.fleet import pad_position
from aerolink.sim.state import AircraftState, WindField, WorldState

NO_DEMAND = DemandConfig(peak_rate_per_hour=0.0, off_peak_rate_per_hour=0.0)


def make_controller(
    net: Network,
    placements: dict[str, str],
    advisor=None,
    pad_capacity: dict[str, int] | None = None,
    **cfg,
) -> Controller:
    pads = padlib.init_pads(net, pad_capacity)
    fleet = {}
    for i, (aid, node) in enumerate(sorted(placements.items())):
        padlib.occupy(pads[node], aid)
        fleet[aid] = AircraftState(
            aircraft_id=aid,
            home_node=node,
            status="parked",
            current_node=node,
            position=pad_position(net, node),
            rng=np.random.default_rng(i),
            telemetry_rng=np.random.default_rng(100 + i),
        )
    world = WorldState(t=0.0, aircraft=fleet, pads=pads, rng=np.random.default_rng(7), wind=WindField(0, 0, 0))
    clock = SimClock(datetime(2026, 11, 20, 12, tzinfo=UTC), cfg.pop("dt_s", 1.0))
    config = ControllerConfig(
        dt_s=clock.dt_s,
        demand=cfg.pop("demand", NO_DEMAND),
        cruise_speed_sigma=0.0,
        **cfg,
    )
    return Controller(net, world, clock, advisor or ShortestPathAdvisor(net), config)


def run_until(ctl: Controller, pred, max_steps=20_000, check=None):
    for _ in range(max_steps):
        ctl.step()
        if check:
            check(ctl)
        if pred(ctl):
            return
    raise AssertionError("condition never met")


def kinds(ctl, aid=None):
    return [e["kind"] for e in ctl.world.events if aid is None or e.get("aircraft_id") == aid]


def pad_invariant(ctl: Controller):
    for p in ctl.world.pads.values():
        assert len(p.occupants) <= p.capacity, p
        assert len(set(p.occupants)) == len(p.occupants)
        assert not set(p.occupants) & set(p.queue)
    for ac in ctl.world.aircraft.values():
        held = [n for n, p in ctl.world.pads.items() if ac.aircraft_id in p.occupants]
        if ac.status in ("parked", "turnaround", "landing"):
            assert len(held) == 1
        assert len(held) <= 1


# ------------------------------------------------------------------ basics
def test_simple_trip_lifecycle(line_network: Network):
    ctl = make_controller(line_network, {"p1": "a"}, turnaround_s=60)
    assert ctl.request_trip("p1", "b")
    ac = ctl.world.aircraft["p1"]
    assert "p1" not in ctl.world.pads["a"].occupants
    assert ac.status == "climbing" and ac.current_node is None
    run_until(ctl, lambda c: ac.status == "parked", check=pad_invariant)
    assert ac.current_node == "b" and ac.velocity_mps == 0
    assert ctl.world.pads["b"].occupants == ["p1"]
    assert kinds(ctl, "p1") == ["departure", "pad_requested", "pad_cleared", "landing", "arrival", "ready"]
    arrival = next(e for e in ctl.world.events if e["kind"] == "arrival")
    landing = next(e for e in ctl.world.events if e["kind"] == "landing")
    ready = next(e for e in ctl.world.events if e["kind"] == "ready")
    assert arrival["t"] - landing["t"] == pytest.approx(padlib.LANDING_DURATION_S)
    assert ready["t"] - arrival["t"] == pytest.approx(60)
    assert ac.battery_soc == 1.0
    plan = ctl.world.planned[0]
    assert plan.path == ["a", "w1", "w2", "b"] and plan.flown == ["a", "w1", "w2"]
    assert set(plan.eta_by_node) == {"w1", "w2", "b"}


def test_request_trip_rejects_invalid(line_network: Network):
    ctl = make_controller(line_network, {"p1": "a"})
    assert not ctl.request_trip("p1", "a")  # already there
    assert not ctl.request_trip("p1", "h")  # helipad: not served for passenger
    assert "route_unavailable" in kinds(ctl)
    assert ctl.world.aircraft["p1"].status == "parked"
    assert ctl.world.pads["a"].occupants == ["p1"]
    ctl.request_trip("p1", "b")
    assert not ctl.request_trip("p1", "c")  # already airborne


def test_flight_ids_are_seeded_and_unique(line_network: Network):
    def ids():
        ctl = make_controller(line_network, {"p1": "a", "p2": "c"})
        ctl.request_trip("p1", "b")
        ctl.request_trip("p2", "a")
        return [str(p.flight_id) for p in ctl.world.planned]

    a, b = ids(), ids()
    assert a == b and len(set(a)) == 2


# ------------------------------------------------------------- contention
def test_holds_when_pad_full_then_lands_after_it_frees(line_network: Network):
    ctl = make_controller(line_network, {"p1": "a", "p2": "b"}, turnaround_s=30, max_hold_s=10_000)
    ctl.request_trip("p1", "b")
    p1 = ctl.world.aircraft["p1"]
    run_until(ctl, lambda c: p1.status == "holding", check=pad_invariant)
    assert p1.remaining_route_m() == pytest.approx(padlib.HOLD_DISTANCE_M, abs=1e-6)
    assert ctl.world.pads["b"].queue == ["p1"]
    for _ in range(30):
        ctl.step()
        assert p1.status == "holding" and p1.velocity_mps == 0
    ctl.request_trip("p2", "c")
    run_until(ctl, lambda c: p1.status == "parked", check=pad_invariant)
    assert p1.current_node == "b"
    ev = [e for e in ctl.world.events if e.get("aircraft_id") == "p1"]
    assert [e["kind"] for e in ev] == [
        "departure",
        "pad_requested",
        "hold_start",
        "pad_cleared",
        "hold_end",
        "landing",
        "arrival",
        "ready",
    ]
    assert next(e for e in ev if e["kind"] == "hold_end")["held_s"] >= 30


def test_queue_is_first_come_first_served(line_network: Network):
    """Two aircraft wait for the single slot at b; the earlier requester lands first."""
    ctl = make_controller(
        line_network,
        {"p1": "a", "p2": "c", "p3": "b"},
        max_hold_s=10_000,
        pad_capacity={"c": 2},
    )
    ctl.request_trip("p1", "b")  # long way: a -> b
    ctl.request_trip("p2", "b")  # short way: c -> w2 -> b; requests pad first
    run_until(ctl, lambda c: c.world.aircraft["p1"].status == "holding" and c.world.aircraft["p2"].status == "holding")
    assert ctl.world.pads["b"].queue == ["p2", "p1"]
    ctl.request_trip("p3", "a")
    run_until(ctl, lambda c: any(e["kind"] == "arrival" for e in c.world.events), check=pad_invariant)
    assert next(e for e in ctl.world.events if e["kind"] == "arrival")["aircraft_id"] == "p2"
    assert ctl.world.aircraft["p1"].status == "holding"


def test_diversion_after_max_hold(line_network: Network):
    ctl = make_controller(line_network, {"p1": "a", "p2": "b"}, max_hold_s=60)
    ctl.request_trip("p1", "b")
    p1 = ctl.world.aircraft["p1"]
    run_until(ctl, lambda c: p1.status == "parked", check=pad_invariant)
    assert p1.current_node == "c"
    div = next(e for e in ctl.world.events if e["kind"] == "diversion")
    hold = next(e for e in ctl.world.events if e["kind"] == "hold_start")
    assert div["from_node"] == "b" and div["to_node"] == "c"
    assert div["t"] - hold["t"] == pytest.approx(60)
    assert "p1" not in ctl.world.pads["b"].queue
    arrival = next(e for e in ctl.world.events if e["kind"] == "arrival")
    assert arrival["diverted"] is True and arrival["node"] == "c"
    assert ctl.world.planned[0].path[-1] == "c"


def test_diversion_unavailable_keeps_holding(line_network: Network):
    ctl = make_controller(
        line_network,
        {"p1": "a", "p2": "b", "p3": "c", "p4": "c"},
        max_hold_s=30,
    )
    ctl.request_trip("p1", "b")
    padlib.occupy(ctl.world.pads["a"], "ground-vehicle")  # origin pad taken behind it
    p1 = ctl.world.aircraft["p1"]
    run_until(ctl, lambda c: "diversion_unavailable" in kinds(c))
    assert p1.status == "holding"
    assert p1.active_flight is not None
    assert p1.active_flight.destination_node == "b" and "p1" in ctl.world.pads["b"].queue
    # A slot at the origin frees: the next attempt diverts back there.
    padlib.release(ctl.world.pads["a"], "ground-vehicle")
    run_until(ctl, lambda c: "diversion" in kinds(c), check=pad_invariant)
    run_until(ctl, lambda c: p1.status == "parked", check=pad_invariant)
    assert p1.current_node == "a"


def test_slow_aircraft_never_overflows_pads_under_stress(line_network: Network):
    """Everybody flies to the one-slot pad at b; capacity is never exceeded."""
    placements = {"p1": "a", "p2": "c", "p3": "c"}
    ctl = make_controller(line_network, placements, max_hold_s=10_000, turnaround_s=20)
    for aid in ("p1", "p2", "p3"):
        ctl.request_trip(aid, "b")
    cleared: list[str] = []

    def chain(c):
        pad_invariant(c)
        for aid in ("p1", "p2", "p3"):
            ac = c.world.aircraft[aid]
            if ac.status == "parked" and ac.current_node == "b" and aid not in cleared:
                cleared.append(aid)
                c.request_trip(aid, "a")

    run_until(ctl, lambda c: len(cleared) == 3, check=chain)


# ----------------------------------------------------------------- demand
def test_passenger_demand_drives_trips(line_network: Network):
    busy = DemandConfig(peak_rate_per_hour=20.0, off_peak_rate_per_hour=20.0)
    ctl = make_controller(line_network, {"p1": "a", "p2": "c"}, demand=busy, turnaround_s=60)
    for _ in range(3600):
        ctl.step()
        pad_invariant(ctl)
    assert kinds(ctl).count("departure") >= 4
    for e in ctl.world.events:
        if e["kind"] == "departure":
            assert e["origin"] != e["destination"]


def test_events_are_time_ordered(line_network: Network):
    busy = DemandConfig(peak_rate_per_hour=20.0, off_peak_rate_per_hour=20.0)
    ctl = make_controller(line_network, {"p1": "a", "p2": "c"}, demand=busy)
    for _ in range(2000):
        ctl.step()
    ts = [e["t"] for e in ctl.world.events]
    assert ts == sorted(ts)
