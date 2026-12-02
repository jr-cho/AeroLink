"""E1 regression tests: one focused test per simulator/route-engine fix made at the M5/M6 hand-off
(.work/PLAN.md bugs 1-8) and per fix made while building the E1 metrics and congestion scenarios."""

from __future__ import annotations

from uuid import uuid4

import pytest
from conftest import make_network, site, wp
from test_sim_controller import make_controller
from test_sim_reach import far_network, kinds  # noqa: F401  (far_network is a fixture)

from aerolink.forecast.cv import CVForecaster
from aerolink.network import Network
from aerolink.routing.aerolink import AeroLinkAdvisor, AeroLinkRouteAdvisorWrapper
from aerolink.sim import events as evlib
from aerolink.sim import run_simulation
from aerolink.sim.fleet import choose_destination
from aerolink.sim.physics import segment_length_m
from aerolink.sim.scenarios import scenario_from_dict
from aerolink.sim.state import FlightPlan
from aerolink.sim.world_config import EnergyConfig, WorldToggles

ENERGY = WorldToggles(energy=True)
RESERVE = EnergyConfig().reserve_soc


def plan(path: list[str], etas: dict[str, float], purpose: str = "passenger") -> FlightPlan:
    return FlightPlan(
        flight_id=uuid4(),
        request_id=uuid4(),
        route_id=uuid4(),
        path=path,
        destination_node=path[-1],
        departure_time=min(etas.values()),
        eta_by_node=etas,
        purpose=purpose,  # ty: ignore[invalid-argument-type]
    )


# ---------------------------------------------------------------- 1. one reachability rule
# ---------------------------------------------------------------- 2. one route_unavailable per stuck dispatch
# ---------------------------------------------------------------- 3. destinations reachable on a full battery
def test_destinations_are_reachable_on_a_full_battery(far_network: Network):  # noqa: F811
    import numpy as np

    ctl = make_controller(far_network, {"p1": "s"}, world=ENERGY)
    ac = ctl.world.aircraft["p1"]
    ac.battery_soc = 0.05  # a flat battery does not matter: the aircraft charges first
    rng = np.random.default_rng(0)
    energy = EnergyConfig()
    # from s only x (80 km) fits one battery; h1 (165 km) and h2 (200 km) never do
    assert {choose_destination(far_network, ac, rng, 0.0, energy) for _ in range(20)} == {"x"}
    ac.current_node = "h1"
    ac.home_node = "h1"
    assert choose_destination(far_network, ac, rng, 0.0, energy) is None  # nothing in range of a full battery
    assert choose_destination(far_network, ac, rng, 0.0, None) is None  # same without the energy model


# ---------------------------------------------------------------- 4. parked aircraft keep charging; due trip waits
def test_parked_aircraft_keep_charging(line_network: Network):
    ctl = make_controller(line_network, {"p1": "a"}, world=ENERGY)
    ac = ctl.world.aircraft["p1"]
    ac.battery_soc = 0.5
    for _ in range(100):
        ctl.step()
    assert ac.battery_soc == pytest.approx(0.5 + 100 * EnergyConfig().charge_rate_soc_per_s)


def test_due_trip_waits_to_charge_then_departs(line_network: Network):
    ctl = make_controller(line_network, {"p1": "a"}, world=ENERGY)
    ac = ctl.world.aircraft["p1"]
    ac.battery_soc = 0.05
    ac.next_trip_s = 0.0
    ctl.step()
    (wait,) = kinds(ctl, evlib.CHARGE_WAIT)
    assert wait["destination"] in {"b", "c"} and kinds(ctl, evlib.TRIP_REJECTED) == []
    for _ in range(700):  # about 320 s of charging at 0.001 per second
        ctl.step()
    assert len(kinds(ctl, evlib.CHARGE_WAIT)) == 1  # one event per wait, not per step
    (dep,) = kinds(ctl, evlib.DEPARTURE)
    assert dep["destination"] == wait["destination"]  # the trip that was due, not a new draw
    assert dep["ground_delay_s"] > 0  # the wait shows up as ground delay, not hidden


def test_trip_that_fits_no_battery_is_rejected(line_network: Network):
    """A trip no full battery can fly is still rejected (and not retried every step)."""
    nodes = {"a": site(28.0, -81.5, ["passenger"]), "z": site(31.0, -81.5, ["passenger"])}  # ~330 km apart
    net = make_network(nodes, [("a", "z", 330_000.0)])
    ctl = make_controller(net, {"p1": "a"}, world=ENERGY)
    ctl.world.aircraft["p1"].next_trip_s = 0.0
    for _ in range(3):
        ctl.step()
    (rej,) = kinds(ctl, evlib.TRIP_REJECTED)
    assert rej["destination"] is None and kinds(ctl, evlib.CHARGE_WAIT) == []


# ---------------------------------------------------------------- 7. wrappers see the planned flights
def test_advisor_sees_flights_already_planned(line_network: Network):
    advisor = AeroLinkRouteAdvisorWrapper(AeroLinkAdvisor(line_network, CVForecaster(line_network)))
    ctl = make_controller(line_network, {"p1": "a", "p2": "c"}, advisor=advisor)
    advisor.bind(ctl.world, ctl)
    assert ctl.request_trip("p1", "b")
    assert [p.destination_node for p in advisor.advisor.planned_flights()] == ["b"]
    # p2 would land after p1 at the one-pad site: the engine knows, because it sees p1's plan
    (best, *_) = advisor.predict("c", "b", 200.0)
    assert best.predicted_pad_wait_s > 0.0


# ---------------------------------------------------------------- 8. one traffic picture per request
def diamond() -> Network:
    """a --- m1 --- b (short)  and  a --- m2 --- b (about 8% longer)."""
    nodes = {
        "a": site(28.00, -81.50, ["passenger"]),
        "m1": wp(28.10, -81.50),
        "m2": wp(28.10, -81.45),
        "b": site(28.20, -81.50, ["passenger"]),
    }
    pairs = [("a", "m1"), ("m1", "b"), ("a", "m2"), ("m2", "b")]
    edges = [
        (u, v, segment_length_m((nodes[u]["lon"], nodes[u]["lat"]), (nodes[v]["lon"], nodes[v]["lat"])))
        for u, v in pairs
    ]
    return make_network(nodes, edges)


# ---------------------------------------------------------------- E1 sim fixes found building the scenarios
def _scenario(**kw) -> dict:
    base = {
        "duration_s": 1500,
        "start_time": "2026-11-20T07:00:00-05:00",
        "fleet": {"passenger": 2},
        "world": {"separation": True, "schedules": True},
        "demand": {"peak_rate_per_hour": 0.0, "off_peak_rate_per_hour": 0.0},
        "pad_turnaround_time_s": 60,
    }
    base.update(kw)
    return base


def test_shuttle_departs_at_each_repeat_time_not_all_at_once(fl_network: Network):
    leg = {"aircraft": "passenger", "origin": "ev-sef", "destination": "ev-lal", "departure_local": "07:01:00"}
    sc = scenario_from_dict(_scenario(schedule=[{**leg, "repeat_every_s": 600}]))
    ev = run_simulation(fl_network, sc, record_truth=False).events
    fired = [e["t"] for e in ev if e["kind"] in (evlib.SCHEDULED_DEPARTURE, evlib.SCHEDULE_CONFLICT)]
    assert fired == [60.0, 660.0, 1260.0]  # was: every repeat fired at the first time


def test_legs_scheduled_for_the_same_minute_from_different_sites_both_depart(fl_network: Network):
    sc = scenario_from_dict(
        _scenario(
            fleet_staging={"ev-sef": 1, "ev-lal": 1},
            schedule=[
                {
                    "aircraft": "passenger",
                    "origin": "ev-sef",
                    "destination": "ev-suntrax",
                    "departure_local": "07:01:00",
                },
                {
                    "aircraft": "passenger",
                    "origin": "ev-lal",
                    "destination": "ev-suntrax",
                    "departure_local": "07:01:00",
                },
            ],
        )
    )
    ev = run_simulation(fl_network, sc, record_truth=False).events
    assert sorted(e["origin"] for e in ev if e["kind"] == evlib.SCHEDULED_DEPARTURE) == ["ev-lal", "ev-sef"]


def test_scheduled_leg_waiting_for_a_free_pad_departs_late_instead_of_being_dropped(fl_network: Network):
    """Three legs 10 s apart from one site: takeoffs queue, and the legs wait rather than become conflicts."""
    leg = {"aircraft": "passenger", "origin": "ev-suntrax", "destination": "ev-lal"}
    sc = scenario_from_dict(
        _scenario(
            fleet={"passenger": 3},
            fleet_staging={"ev-suntrax": 3},
            world={"separation": True, "schedules": True, "energy": True, "pad_booking": True},
            schedule=[{**leg, "departure_local": f"07:01:{s:02d}"} for s in (0, 10, 20)],
        )
    )
    res = run_simulation(fl_network, sc, check_invariants=True, record_truth=False)
    ev = res.events
    assert res.violations == []
    assert [e for e in ev if e["kind"] == evlib.SCHEDULE_CONFLICT] == []  # was: legs 2 and 3 dropped
    deps = [e for e in ev if e["kind"] == evlib.DEPARTURE]
    assert [d["request_t"] for d in deps] == [60.0, 70.0, 80.0]  # the request time is the schedule time
    assert deps[0]["ground_delay_s"] == 0.0 and all(d["ground_delay_s"] > 0.0 for d in deps[1:])


def test_fleet_staging_places_aircraft_and_empty_staging_changes_nothing(fl_network: Network):
    staged = scenario_from_dict(_scenario(fleet={"passenger": 3}, fleet_staging={"ev-orl": 2}))
    res = run_simulation(fl_network, staged.with_overrides(duration_s=5), record_truth=False)
    homes = [a.home_node for a in res.final_world.aircraft.values()]
    assert homes.count("ev-orl") >= 2
    plain = scenario_from_dict(_scenario(fleet={"passenger": 3}))
    assert plain.fleet_staging == {}
    with pytest.raises(ValueError, match="staging"):
        scenario_from_dict(_scenario(fleet_staging={"ev-orl": 5}))


def test_gbm_features_are_set_per_candidate_route_when_scoring_options():
    """Each candidate is scored with the traffic_ahead/local_hour of its own path, not the last option's leftover."""
    from aerolink.forecast.gbm import GBMForecaster

    net = diamond()
    cv = CVForecaster(net)
    seen: list[tuple[tuple[str, ...], float, float | None]] = []

    class Recording(GBMForecaster):
        def __init__(self):  # no trained model needed: only the inputs are of interest
            self.traffic_ahead = -1.0
            self.local_hour = -1.0

        def predict_eta(self, path, origin_t_s, track=None, current_speed_mps=None):
            seen.append((tuple(path), self.traffic_ahead, self.local_hour))
            return cv.predict_eta(path, origin_t_s)

    adv = AeroLinkAdvisor(net, Recording())
    others = [plan(["x", "m1", "y"], {"m1": 100.0 + i}) for i in range(3)]  # three flights through m1 only
    adv.request_routes("a", "b", 0.0, others)
    by_path = {p: ahead for p, ahead, _ in seen}
    assert by_path[("a", "m1", "b")] == 3.0  # the short route meets all three
    assert by_path[("a", "m2", "b")] == 0.0  # the alternative meets none: not the other's leftover
    assert all(hour == adv.local_hour(0.0) for _, _, hour in seen)


def test_in_flight_queries_pass_the_current_speed_and_departures_do_not():
    """GBM treats a query without an observed speed as a from-rest departure (``from_rest`` = 1)."""
    from aerolink.forecast.gbm import GBMForecaster

    net = diamond()
    cv = CVForecaster(net)
    speeds: list[float | None] = []

    class Recording(GBMForecaster):
        def __init__(self):
            self.traffic_ahead = 0.0
            self.local_hour = 0.0

        def predict_eta(self, path, origin_t_s, track=None, current_speed_mps=None):
            speeds.append(current_speed_mps)
            return cv.predict_eta(path, origin_t_s)

    adv = AeroLinkAdvisor(net, Recording())
    wrapper = AeroLinkRouteAdvisorWrapper(adv)
    ctl = make_controller(net, {"p1": "a"}, advisor=wrapper)
    wrapper.bind(ctl.world, ctl)
    assert ctl.request_trip("p1", "b")  # a departure request
    assert speeds and all(v is None for v in speeds)  # no observed speed: from_rest
    speeds.clear()
    adv.request_routes("a", "b", 0.0, [], current_speed_mps=57.0)  # an in-flight query
    assert speeds and all(v == 57.0 for v in speeds)
