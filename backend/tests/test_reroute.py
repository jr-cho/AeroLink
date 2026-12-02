"""The in-flight reroute advisor (scoring, offer identity, clearing), the offer in the pilot snapshot and the
``POST /api/flights/{id}/reroute`` decision endpoint. The simulator is faked: its own switch is tested elsewhere."""

from __future__ import annotations

import asyncio
import functools
import json
import re
import time
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from conftest import MakeSettings, portal_of, validator
from fastapi.testclient import TestClient
from helpers import same_loop, tel

from aerolink import contracts as c
from aerolink.forecast.features import TrafficObservation, build_observation
from aerolink.network import Network
from aerolink.service import devices
from aerolink.service import reroute as rr
from aerolink.service.planner import Planner
from aerolink.service.store import Store
from aerolink.sim.demo_flight import DemoFlightError, DemoFlightUnavailable, SwitchPointPassed
from aerolink.vehicle import VEHICLE

ORIGIN, DEST = "ev-lal", "ev-water-st"  # the demo aircraft's flight (ev-orl -> ev-water-st does not fit one charge)
FAR = "ev-suntrax"  # a longer approach with a second place to leave the route
I4 = [("wp-plant-city", "wp-lakeland"), ("wp-i4-i75", "wp-plant-city"), ("wp-downtown-tampa", "wp-i4-i75")]
SECONDS = re.compile(r"\d\s*s\b|\bs\)|\bsec", re.I)  # a number of seconds in a text a pilot sees


def mid(net: Network, a: str, b: str) -> tuple[float, float, float]:
    """A position halfway along the leg a -> b at 40 m/s: (lat, lon, ground speed)."""
    pa, pb = net.nodes[a], net.nodes[b]
    return (pa["lat"] + pb["lat"]) / 2, (pa["lon"] + pb["lon"]) / 2, 40.0


def slow_i4(net: Network, ratio: float = 0.4, now: float | None = None) -> dict[str, Any]:
    obs = TrafficObservation(t_s=now or time.time(), edge_ratio={net.edge_between(a, b).edge_id: ratio for a, b in I4})
    return {"observed": obs}


@pytest.fixture
def planner(fl_network: Network, make_settings: MakeSettings) -> Planner:
    return Planner(fl_network, make_settings())


@pytest.fixture(scope="module")
def far_path(fl_network: Network) -> list[str]:
    return fl_network.shortest_paths(FAR, DEST, k=1)[0]


@pytest.fixture(scope="module")
def shortest(fl_network: Network) -> list[str]:
    return fl_network.shortest_paths(ORIGIN, DEST, k=1)[0]


def view(path: list[str], position, blocked=(), previous=None) -> rr.FlightView:
    return rr.FlightView(str(uuid4()), path, position, frozenset(blocked), previous)


def minutes_only(*texts: str) -> None:
    for t in texts:
        assert not SECONDS.search(t), t


# ------------------------------------------------------------------------------------------------ scoring
def test_the_observed_edge_ids_are_the_networks_edge_ids(fl_network: Network):
    """``edge_ratio`` is keyed by ``Edge.edge_id``, which is what the scoring looks up."""
    a, b = "wp-plant-city", "wp-lakeland"
    edge = fl_network.edge_between(a, b)
    pts = edge.geometry  # (lon, lat) vertices; fixes sit on vertices in the middle third, flying at 24 m/s
    mid_pts = pts[len(pts) // 3 : 2 * len(pts) // 3 + 1] or pts[1:-1]
    alt = edge.band_floor_ft * 0.3048 + 50.0
    now = time.time()
    fixes = [
        (now - 60 + 5 * i, mid_pts[i % len(mid_pts)][1], mid_pts[i % len(mid_pts)][0], alt, 24.0) for i in range(12)
    ]
    obs = build_observation(fl_network, {"x": fixes}, now)
    assert obs.edge_ratio == {edge.edge_id: pytest.approx(24.0 / VEHICLE.cruise_speed_mps)}


def test_a_slow_i4_gives_an_offer_through_bartow(planner: Planner, fl_network: Network, shortest: list[str]):
    pos, now = mid(fl_network, ORIGIN, "wp-lakeland"), time.time()
    offer = rr.find_offer(planner, view(shortest, pos), now, [], slow_i4(fl_network, now=now))
    assert offer is not None
    assert offer.switch_node == "wp-lakeland" and "wp-bartow" in offer.path
    assert (
        offer.path[0] == ORIGIN
        and offer.path[-1] == DEST
        and offer.path[: offer.path.index("wp-lakeland") + 1] == (shortest[: shortest.index("wp-lakeland") + 1])
    )
    assert offer.saving_s >= rr.MIN_SAVING_S
    assert offer.saving_s == pytest.approx(offer.current_remaining_s - offer.offered_remaining_s)
    assert "Lakeland (I-4) to Plant City (I-4) ahead" in offer.reason and "40%" in offer.reason
    assert "Bartow" in offer.explanation and "min sooner" in offer.explanation
    minutes_only(offer.reason, offer.explanation)


def test_no_observation_no_offer(planner: Planner, fl_network: Network, shortest: list[str]):
    pos = mid(fl_network, ORIGIN, "wp-lakeland")
    assert rr.find_offer(planner, view(shortest, pos), time.time(), [], {}) is None


def test_the_saving_rules_at_their_boundary():
    assert rr.worth_offering(1000.0, 880.0)  # exactly 120 s and 12 %
    assert not rr.worth_offering(1000.0, 880.001)  # a hair under 120 s
    assert rr.worth_offering(2000.0, 1800.0)  # exactly 10 % (and 200 s)
    assert not rr.worth_offering(2000.0, 1800.001)  # a hair under 10 %
    assert not rr.worth_offering(500.0, 380.001) and rr.worth_offering(500.0, 380.0)  # 120 s is 24 % here


def test_the_rules_apply_to_the_scored_offer(planner: Planner, fl_network: Network, shortest, monkeypatch):
    pos, now = mid(fl_network, ORIGIN, "wp-lakeland"), time.time()
    extras = slow_i4(fl_network, now=now)
    first = rr.find_offer(planner, view(shortest, pos), now, [], extras)
    assert first is not None
    saving = first.saving_s
    monkeypatch.setattr(rr, "MIN_SAVING_S", saving - 0.5)
    assert rr.find_offer(planner, view(shortest, pos), now, [], extras) is not None
    monkeypatch.setattr(rr, "MIN_SAVING_S", saving + 0.5)
    assert rr.find_offer(planner, view(shortest, pos), now, [], extras) is None
    monkeypatch.setattr(rr, "MIN_SAVING_S", 120.0)
    current = planner.remaining_s(shortest, shortest.index("wp-lakeland"), now, pos, [], extras)
    monkeypatch.setattr(rr, "MIN_FRACTION", (saving + 0.5) / current)  # the fraction rule alone now says no
    assert rr.find_offer(planner, view(shortest, pos), now, [], extras) is None
    monkeypatch.setattr(rr, "MIN_FRACTION", (saving - 0.5) / current)
    assert rr.find_offer(planner, view(shortest, pos), now, [], extras) is not None


def test_leg_time_is_the_larger_of_the_ai_and_the_observed_speed(planner: Planner, fl_network: Network, shortest):
    i, now = shortest.index("wp-lakeland"), time.time()
    free = planner.leg_seconds(shortest, i, now, [], {})
    slow = planner.leg_seconds(shortest, i, now, [], slow_i4(fl_network, 0.4, now))
    edge = fl_network.edge_between("wp-lakeland", "wp-plant-city")
    assert slow[0] == pytest.approx(edge.length_m / (VEHICLE.cruise_speed_mps * 0.4))
    assert slow[0] > free[0]
    fast = planner.leg_seconds(shortest, i, now, [], slow_i4(fl_network, 5.0, now))
    assert fast == pytest.approx(free)  # an observed speed above the AI's never shortens a leg


# ------------------------------------------------------------------------------------------------ identity
def test_the_offer_id_is_stable_while_the_best_path_is_the_same(planner: Planner, fl_network: Network, far_path):
    pos, now = mid(fl_network, FAR, "wp-auburndale"), time.time()
    extras = slow_i4(fl_network, 0.25, now)  # slow enough that both ways out (at wp-auburndale, at wp-lakeland) pay
    first = rr.find_offer(planner, view(far_path, pos), now, [], extras)
    assert first is not None and first.switch_node == "wp-lakeland"
    again = rr.find_offer(planner, view(far_path, pos, previous=first), now + 5, [], extras)
    assert again is not None and again.path == first.path and again.offer_id == first.offer_id
    # the numbers refresh while the id stays
    slower = rr.find_offer(planner, view(far_path, pos, previous=first), now + 5, [], slow_i4(fl_network, 0.2, now + 5))
    assert slower is not None and slower.offer_id == first.offer_id and slower.saving_s != first.saving_s
    blocked = [tuple(first.path)]
    other = rr.find_offer(planner, view(far_path, pos, blocked=blocked, previous=first), now, [], extras)
    assert other is not None and other.path != first.path and other.offer_id != first.offer_id
    assert other.switch_node == "wp-auburndale"


def test_a_switch_node_behind_the_aircraft_is_no_offer(planner: Planner, fl_network: Network, shortest):
    now, extras = time.time(), None
    extras = slow_i4(fl_network, now=now)
    before = rr.find_offer(planner, view(shortest, mid(fl_network, ORIGIN, "wp-lakeland")), now, [], extras)
    assert before is not None and before.switch_node == "wp-lakeland"
    past = mid(fl_network, "wp-lakeland", "wp-plant-city")
    assert rr.find_offer(planner, view(shortest, past, previous=before), now, [], extras) is None


# ------------------------------------------------------------------------------------------------ the service
@pytest.fixture
def flying(client: TestClient, fl_network: Network, tmp_path: Path, monkeypatch):
    """A unit aircraft flying the shortest ev-lal -> ev-water-st route, between ev-lal and wp-lakeland, with
    the I-4 corridors observed slow (the planner's observation is fixed, so the periodic check keeps its offers)."""
    rt = client.app.state.rt
    s = client.app.state.settings

    async def prov():
        st = Store.connect(s.database_url)
        try:
            return await devices.provision(st, "unit-01", "N123AL", "https://aerolink.test", tmp_path / "l")
        finally:
            await st.close()

    unit = asyncio.run(prov())
    hdr = {"Authorization": f"Bearer {unit['token']}"}
    node = fl_network.nodes[ORIGIN]
    t0 = datetime.fromtimestamp(time.time() - 30, UTC)
    r = client.post(
        "/api/telemetry",
        content=json.dumps(tel("unit-01", node["lat"], node["lon"], at=t0, speed=0.0, alt=25.0)),
        headers=hdr,
    )
    assert r.status_code == 202
    pilot = same_loop(client)
    assert pilot.post("/api/pair", json={"aircraft_id": "unit-01", "code": unit["code"]}).status_code == 200
    shortest = fl_network.shortest_paths(ORIGIN, DEST, k=1)[0]
    option = rt.planner.option_for_path(shortest, time.time(), [])  # (the engine itself offers no 140 km route)
    row = call(
        client,
        lambda: rt.add_flight(
            aircraft_id="unit-01",
            source="pilot",
            request_id=str(uuid4()),
            option=option,
            departure_s=time.time() - 600,
            status="flying",
        ),
    )
    flight = rt.flight_body(row).model_dump(mode="json", by_alias=True)
    lat, lon, speed = mid(fl_network, ORIGIN, "wp-lakeland")
    assert (
        client.post(
            "/api/telemetry", content=json.dumps(tel("unit-01", lat, lon, speed=speed, alt=800.0)), headers=hdr
        ).status_code
        == 202
    )
    extras = slow_i4(fl_network)
    monkeypatch.setattr(rt.planner, "_engine_extras", lambda t_s: extras)
    return SimpleNamespace(
        client=client,
        pilot=pilot,
        rt=rt,
        hdr=hdr,
        flight=flight,
        fid=flight["flight_id"],
        path=shortest,
        net=fl_network,
    )


def call(client: TestClient, fn, *args, **kwargs):
    """Run ``fn`` (a coroutine function) on the app's event loop."""
    return portal_of(client).call(functools.partial(fn, *args, **kwargs))


def check(f) -> None:
    call(f.client, rr.check_all, f.rt)


def reroute(f, offer_id, decision: str, pilot: TestClient | None = None):
    body = {"schema_version": "5.0", "message_id": str(uuid4()), "offer_id": str(offer_id), "decision": decision}
    return (pilot or f.pilot).post(f"/api/flights/{f.fid}/reroute", json=body)


def test_the_check_offers_and_the_pilot_snapshot_carries_it(flying):
    f = flying
    assert f.rt.pilot_snapshot("unit-01").reroute_offer is None
    check(f)
    offer = f.rt.pilot_snapshot("unit-01").reroute_offer
    assert offer is not None and str(offer.flight_id) == f.fid and offer.switch_node == "wp-lakeland"
    snap = f.rt.pilot_snapshot("unit-01").model_dump(mode="json", by_alias=True)
    assert not list(validator("pilot-snapshot").iter_errors(snap))
    assert snap["reroute_offer"]["offer_id"] == str(offer.offer_id)
    minutes_only(offer.reason, offer.explanation)
    check(f)  # a second check: same path, same id
    assert f.rt.offers[f.fid].offer_id == offer.offer_id


def test_the_offer_goes_when_the_flight_stops_flying(flying):
    f = flying
    check(f)
    assert f.fid in f.rt.offers
    call(f.client, f.rt.set_flight, f.fid, status="landed")
    check(f)
    assert f.fid not in f.rt.offers and f.rt.pilot_snapshot("unit-01").reroute_offer is None


def test_decline_clears_the_offer_and_it_is_never_offered_again(flying):
    f = flying
    check(f)
    offer = f.rt.offers[f.fid]
    r = reroute(f, offer.offer_id, "decline")
    assert r.status_code == 200 and r.json()["option"]["path"] == f.path
    assert f.fid not in f.rt.offers
    check(f)
    assert f.fid not in f.rt.offers  # the only candidate was declined
    assert reroute(f, offer.offer_id, "decline").status_code == 409  # nothing is on offer any more


def test_accept_on_a_unit_switches_the_flights_path(flying):
    f = flying
    check(f)
    offer = f.rt.offers[f.fid]
    r = reroute(f, offer.offer_id, "accept")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["option"]["path"] == offer.path and "wp-bartow" in body["option"]["path"]
    assert not list(validator("flight").iter_errors(body))
    assert body["option"]["explanation"].startswith("Rerouted in flight: about ")
    minutes_only(body["option"]["explanation"])
    row = f.rt.flights[f.fid]
    assert row["path"] == offer.path and row["option"]["path"] == offer.path
    assert row["predicted_eta_s"] == pytest.approx(f.rt.flight_body(row).option.eta.time.timestamp())
    opt_now = f.rt.flight_body(row).option
    assert opt_now.eta.time.timestamp() == pytest.approx(time.time() + opt_now.cost.travel_time_s, abs=30)
    assert set(row["eta_by_node"]) >= {"wp-lakeland", "wp-bartow", DEST}
    stored = call(f.client, f.rt.store.get_flight, f.fid)  # persisted, not only in memory
    assert stored["path"] == offer.path and stored["option"]["path"] == offer.path
    opt = c.RouteOption.model_validate(stored["option"], strict=False)
    assert [s.from_ for s in opt.segments] == opt.path[:-1] and opt.is_recommended and not opt.is_shortest
    assert f.fid not in f.rt.offers


def test_endpoint_errors(flying, client: TestClient):
    f = flying
    check(f)
    offer = f.rt.offers[f.fid]
    assert reroute(f, uuid4(), "accept").status_code == 409
    assert reroute(f, uuid4(), "accept").json()["detail"]["error"] == "offer_expired"
    assert f.pilot.post(f"/api/flights/{f.fid}/reroute", json={"bad": 1}).status_code == 422
    assert f.pilot.post(f"/api/flights/{uuid4()}/reroute", json={}).status_code in (404, 422)
    body = {"schema_version": "5.0", "message_id": str(uuid4()), "offer_id": str(offer.offer_id), "decision": "accept"}
    assert f.pilot.post(f"/api/flights/{uuid4()}/reroute", json=body).json()["detail"]["error"] == "unknown_flight"
    assert same_loop(client).post(f"/api/flights/{f.fid}/reroute", json=body).status_code == 401  # nobody
    # another aircraft's pilot
    other = same_loop(client)
    assert (
        other.post(
            "/api/pair",
            json={"aircraft_id": "demo-01", "code": devices.demo_code("test-pairing-secret-0123456789", "demo-01")},
        ).status_code
        == 200
    )
    r = reroute(f, offer.offer_id, "accept", pilot=other)
    assert r.status_code == 403
    assert f.fid in f.rt.offers  # untouched
    call(client, f.rt.set_flight, f.fid, status="landed")
    r = reroute(f, offer.offer_id, "accept")
    assert r.status_code == 409 and r.json()["detail"]["error"] == "not_flying"


class FakeSim:
    def __init__(self, error: Exception | None):
        self.error, self.calls = error, []

    async def switch_demo_route(self, flight_id: str, new_option: c.RouteOption, switch_node: str) -> None:
        self.calls.append((flight_id, new_option, switch_node))
        if self.error is not None:
            raise self.error

    async def stop(self) -> None:
        return None


@pytest.mark.parametrize(
    ("error", "status", "code", "blocked"),
    [
        (None, 200, None, False),
        (SwitchPointPassed("crossed"), 409, "offer_expired", False),
        (DemoFlightError("cannot fly"), 422, "route_not_flyable", True),
        (DemoFlightUnavailable("slow"), 503, "demo_flight_unavailable", False),
        (RuntimeError("no run"), 409, "offer_expired", False),
    ],
)
def test_accept_on_a_demo_aircraft_goes_through_the_simulator(flying, monkeypatch, error, status, code, blocked):
    f = flying
    check(f)
    offer = f.rt.offers[f.fid]
    sim = FakeSim(error)
    monkeypatch.setattr(f.rt, "kind_of", lambda a: "demo")
    f.rt.sim = sim
    try:
        r = reroute(f, offer.offer_id, "accept")
    finally:
        f.rt.sim = None
    assert r.status_code == status, r.text
    assert len(sim.calls) == 1 and sim.calls[0][0] == f.fid and sim.calls[0][2] == "wp-lakeland"
    assert sim.calls[0][1].path == offer.path
    if code is None:
        assert r.json()["option"]["path"] == offer.path and f.rt.flights[f.fid]["path"] == offer.path
        return
    assert r.json()["detail"]["error"] == code
    assert f.rt.flights[f.fid]["path"] == f.path  # the flight is unchanged
    assert (tuple(offer.path) in f.rt.reroute_blocked.get(f.fid, set())) is blocked
    if code != "demo_flight_unavailable":
        assert f.fid not in f.rt.offers  # cleared; the next one may differ
    else:
        assert f.fid in f.rt.offers  # a retry is allowed


def test_no_text_a_pilot_sees_has_seconds(planner: Planner, fl_network: Network, shortest, far_path):
    now = time.time()
    for path, a, b in [(far_path, FAR, "wp-auburndale"), (shortest, ORIGIN, "wp-lakeland")]:
        for ratio in (0.2, 0.4, 0.7):
            o = rr.find_offer(planner, view(path, mid(fl_network, a, b)), now, [], slow_i4(fl_network, ratio, now))
            if o is not None:
                minutes_only(o.reason, o.explanation)
    ratio_text = rr.find_offer(
        planner, view(shortest, mid(fl_network, ORIGIN, "wp-lakeland")), now, [], slow_i4(fl_network, 0.4, now)
    )
    assert ratio_text is not None
    prev = c.RouteOption.model_validate(
        {**planner.option_for_path(shortest, now, []).model_dump(mode="json")}, strict=False
    )
    opt = planner.reroute_option(
        ratio_text.path, shortest.index("wp-lakeland"), now, [], prev, mid(fl_network, ORIGIN, "wp-lakeland")
    )
    minutes_only(opt.explanation)
    assert "via Bartow" in opt.explanation
    assert opt.eta.time.timestamp() == pytest.approx(now + opt.cost.travel_time_s)
    assert opt.eta.p10 <= opt.eta.time <= opt.eta.p90
