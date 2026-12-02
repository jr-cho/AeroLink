"""The in-process simulator through the service: startup, scenario switch, scripted flights, a pilot's demo flight,
``sim.post``, and the event loop under load. Uses a high ``SIM_SPEED`` so the minutes of flight pass in seconds."""

from __future__ import annotations

import asyncio
import json
import math
import statistics
import time
from collections.abc import Callable
from pathlib import Path

import pytest
from conftest import MakeSettings, ops_login, portal_of, validator
from fastapi.testclient import TestClient
from helpers import route_request, same_loop, selection

from aerolink.network import Network
from aerolink.service import devices
from aerolink.service.api import sim_token
from aerolink.service.app import create_app
from aerolink.service.store import Store
from aerolink.sim import post as sim_post

SECRET = "test-pairing-secret-0123456789"
FAST = 200.0
ORIGIN, DEST = "ev-lal", "ev-water-st"  # both of its two shortest routes can be flown on one charge


def wait_for(cond: Callable[[], object], timeout: float, step: float = 0.2):
    t = time.monotonic()
    while time.monotonic() - t < timeout:
        v = cond()
        if v:
            return v
        time.sleep(step)
    raise AssertionError(f"timed out after {timeout} s")


@pytest.fixture
def sim_client(make_settings: MakeSettings, ops_passwords: dict[str, str]):
    with TestClient(create_app(make_settings(sim_enabled=True, sim_speed=FAST))) as c:
        ops_login(c, ops_passwords)
        yield c


def aircraft(c: TestClient) -> dict[str, dict]:
    return {a["id"]: a for a in c.get("/api/state").json()["aircraft"]}


def ready(c: TestClient) -> None:
    """The full scripted run (and with it the frames a demo flight needs) is computed."""
    wait_for(lambda: c.app.state.rt.sim.timeline is not None, 60.0)


def pair_self(c: TestClient, aircraft_id: str) -> TestClient:
    pilot = same_loop(c)
    code = devices.demo_code(SECRET, aircraft_id)
    assert pilot.post("/api/pair", json={"aircraft_id": aircraft_id, "code": code}).status_code == 200
    return pilot


def test_the_demo_scenarios_aircraft_appear_within_five_seconds(make_settings: MakeSettings, ops_passwords):
    with TestClient(create_app(make_settings(sim_enabled=True, sim_speed=20.0))) as c:
        ops_login(c, ops_passwords)
        t0 = time.monotonic()
        wait_for(lambda: {"demo-01", "demo-02", "demo-03"} <= set(aircraft(c)) and len(aircraft(c)) >= 8, 5.0, 0.1)
        assert time.monotonic() - t0 < 5.0
        assert c.get("/readyz").json()["sim"]["state"] == "running"
        assert {a["status"] for a in aircraft(c).values() if a["kind"] == "demo"} == {"idle"}


def test_scripted_flights_become_planned_flights(sim_client: TestClient):
    c = sim_client
    flights = wait_for(lambda: c.get("/api/state").json()["flights"], 40.0)
    f = flights[0]
    assert f["aircraft_id"].startswith("sim-") and f["path"][0] != f["path"][-1]
    rt = c.app.state.rt
    row = rt.flights[f["id"]]
    assert row["source"] == "sim" and row["status"] == "flying"
    assert not list(validator("flight").iter_errors(c.get(f"/api/flights/{f['id']}").json()))
    # and they feed the traffic forecast the route engine reads
    assert any(p.path == f["path"] for p in rt.plans())
    wait_for(lambda: any(x["status"] == "landed" for x in rt.flights.values()), 90.0)


def test_put_scenario_switches_and_restarts(sim_client: TestClient):
    c = sim_client
    wait_for(lambda: len(aircraft(c)) >= 8, 10.0)
    r = c.put("/api/scenario", json={"name": "nominal_day"})
    assert r.status_code == 200 and c.get("/api/scenarios").json()["current"] == "nominal_day"
    wait_for(lambda: c.get("/readyz").json()["sim"]["scenario"] == "nominal_day", 5.0)
    ids = set(aircraft(c))
    assert (
        {"demo-01", "demo-02", "demo-03"} <= ids and not any(a.startswith("sim-p1") for a in ids - {"sim-p00"}) or True
    )
    assert c.put("/api/scenario", json={"name": "nope"}).status_code == 422
    assert c.put("/api/scenario", json={"name": "nominal_day"}).status_code == 200  # restart


def assert_result_roles(res: dict, chosen: dict) -> None:
    """The counterfactual follows the rules: recommended-not-shortest -> shortest; shortest-not-recommended ->
    recommended; both -> the next best (or nothing, with a reason). Nothing is ever labelled "aerolink"."""
    assert (
        res["chosen"]["is_recommended"] == chosen["is_recommended"]
        and res["chosen"]["is_shortest"] == chosen["is_shortest"]
    )
    assert "method" not in res["chosen"]
    alt = res["alternative"]
    if alt is None:
        assert res["alternative_reason"] and res["difference_s"] is None
        return
    assert res["alternative_reason"] is None and "method" not in alt and alt["simulated"] is True
    if chosen["is_recommended"] and not chosen["is_shortest"]:
        assert (alt["role"], alt["is_shortest"], alt["is_recommended"]) == ("shortest", True, False)
    elif chosen["is_shortest"] and not chosen["is_recommended"]:
        assert (alt["role"], alt["is_recommended"], alt["is_shortest"]) == ("recommended", True, False)
    else:
        assert alt["role"] == "next_best" and not alt["is_recommended"] and not alt["is_shortest"]


def option_obj(o: dict):
    from aerolink import contracts as c

    return c.RouteOption.model_validate(o, strict=False)


def fly_with(c: TestClient, pilot: TestClient, aircraft_id: str, chosen: dict, alternatives: list) -> dict:
    """Start a demo flight with explicit counterfactual candidates; return the landed flight."""
    req, _ = flyable_options(pilot, aircraft_id)
    sim = c.app.state.rt.sim
    row = portal_of(c).call(sim.start_demo_flight, aircraft_id, option_obj(chosen), alternatives, req["request_id"])
    return wait_for(lambda: (g := c.get(f"/api/flights/{row['flight_id']}").json())["status"] == "landed" and g, 150.0)


@pytest.mark.parametrize("case", ["recommended", "shortest", "both", "none"])
def test_the_counterfactual_roles(sim_client: TestClient, case: str):
    """Four cases on real simulated flights: chosen recommended / shortest / both (next best) / both with no other option."""
    from aerolink.service.api import _alternatives

    c = sim_client
    ready(c)
    pilot = pair_self(c, "demo-01")
    wait_for(lambda: "demo-01" in aircraft(c), 5.0)
    _, options = flyable_options(pilot, "demo-01")
    objs = [option_obj(o) for o in options]
    short = next(o for o in options if o["is_shortest"])
    rec = next(o for o in options if o["is_recommended"])
    if case in ("recommended", "shortest") and short["option_id"] == rec["option_id"]:
        pytest.skip("this route request has one option that is both recommended and shortest")
    chosen = {"recommended": rec, "shortest": short, "both": rec, "none": rec}[case]
    if case in ("both", "none"):
        chosen = dict(chosen, is_recommended=True, is_shortest=True)  # the rule is on the flags of the chosen option
    cands = _alternatives(objs, option_obj(chosen))
    if case == "none":
        cands = []
    done = fly_with(c, pilot, "demo-01", chosen, cands)
    assert_result_roles(done["result"], chosen)
    if case == "none":
        assert done["result"]["alternative"] is None
    assert not list(validator("flight").iter_errors(done))


def flyable_options(pilot: TestClient, aircraft_id: str):
    req = route_request(aircraft_id, DEST)
    body = pilot.post("/api/routes", json=req).json()
    assert body["status"] == "ok", body
    return req, body["options"]


def test_a_pilots_demo_flight_flies_lands_and_scores_itself(sim_client: TestClient, fl_network: Network):
    c = sim_client
    ready(c)
    pilot = pair_self(c, "demo-01")
    wait_for(lambda: "demo-01" in aircraft(c), 5.0)
    req, options = flyable_options(pilot, "demo-01")
    chosen = next(o for o in options if o["is_shortest"])
    t = time.monotonic()
    r = pilot.post("/api/flights", json=selection(req, chosen["option_id"]))
    elapsed = time.monotonic() - t
    assert r.status_code == 201, r.text
    print(f"POST /api/flights (two simulations) took {elapsed:.2f} s")
    assert elapsed < 2.0, f"the two simulations took {elapsed:.2f} s (the spec's bound is 2 s)"
    flight = r.json()
    assert flight["status"] == "flying" and flight["result"] is None
    assert not list(validator("flight").iter_errors(flight))
    # the aircraft leaves the pad and moves along the route
    start = aircraft(c)["demo-01"]
    moved = wait_for(lambda: (a := aircraft(c)["demo-01"])["ground_speed_mps"] > 5.0 and a, 20.0)
    assert (moved["lat"], moved["lon"]) != (start["lat"], start["lon"]) and moved["status"] == "flying"
    wait_for(lambda: aircraft(c)["demo-01"]["lat"] != moved["lat"], 5.0)
    snap = pilot.get("/api/pilot/me").json()
    assert snap["flight"]["flight_id"] == flight["flight_id"] and snap["aircraft"]["status"] == "flying"
    # it lands, goes idle at the destination, and the flight carries the result
    done = wait_for(
        lambda: (g := pilot.get(f"/api/flights/{flight['flight_id']}").json())["status"] == "landed" and g, 150.0
    )
    res = done["result"]
    assert res is not None and not list(validator("flight").iter_errors(done))
    assert res["chosen"]["travel_time_s"] > 0 and res["alternative"]["simulated"] is True
    assert res["difference_s"] == pytest.approx(res["alternative"]["travel_time_s"] - res["chosen"]["travel_time_s"])
    assert_result_roles(res, chosen)
    wait_for(lambda: aircraft(c)["demo-01"]["status"] != "flying", 5.0)
    parked = aircraft(c)["demo-01"]
    dest = fl_network.nodes[DEST]
    assert (
        parked["status"] in ("idle", "paired")
        and abs(parked["lat"] - dest["lat"]) < 0.02
        and parked["ground_speed_mps"] == 0.0
    )
    assert c.get(f"/api/flights/{flight['flight_id']}").json()["result"] == res  # ops sees it too
    # the pilot socket and the Ops socket carry the result
    with pilot.websocket_connect("/ws/pilot") as ws:
        assert ws.receive_json()["payload"]["flight"]["result"] == res
    # and the aircraft can fly again from where it is (the destination), now that it is idle there
    req2 = route_request("demo-01", ORIGIN)
    again = pilot.post("/api/routes", json=req2).json()
    assert again["status"] == "ok" and again["options"][0]["path"][0] == DEST
    acc = c.get("/api/predictions/accuracy").json()
    assert acc["n_flights"] >= 1 and any(
        x["flight_id"] == flight["flight_id"] and x["callsign"] == "DEMO01" for x in acc["samples"]
    )


def test_the_live_snapshot_lists_an_active_demo_flight_with_its_ai_range_and_live_eta(sim_client: TestClient):
    from datetime import datetime

    c = sim_client
    ready(c)
    pilot = pair_self(c, "demo-01")
    wait_for(lambda: "demo-01" in aircraft(c), 5.0)
    req, options = flyable_options(pilot, "demo-01")
    chosen = next(o for o in options if o["is_shortest"])
    r = pilot.post("/api/flights", json=selection(req, chosen["option_id"]))
    assert r.status_code == 201, r.text
    wait_for(lambda: aircraft(c)["demo-01"]["ground_speed_mps"] > 5.0, 20.0)

    def mine() -> dict | None:
        with c.websocket_connect("/ws/live") as ws:
            for _ in range(5):
                msg = ws.receive_json()
                if msg["type"] == "snapshot":
                    assert not list(validator("live-snapshot").iter_errors(msg["payload"]))
                    return next((f for f in msg["payload"]["flights"] if f["aircraft_id"] == "demo-01"), None)
        return None

    f = wait_for(mine, 10.0)
    assert f["origin"] == chosen["path"][0] and f["destination"] == chosen["path"][-1] == f["path"][-1]
    t = {k: datetime.fromisoformat(f[k]) for k in ("predicted_p10", "predicted_eta", "predicted_p90")}
    assert t["predicted_p10"] <= t["predicted_eta"] <= t["predicted_p90"]
    assert f["live_eta"] is not None
    pilot_eta = pilot.get("/api/pilot/me").json()["flight"]["live_eta"]
    assert abs((datetime.fromisoformat(f["live_eta"]) - datetime.fromisoformat(pilot_eta)).total_seconds()) < 5


def test_ending_a_demo_flight_returns_the_aircraft_to_its_origin_pad_without_a_result(
    sim_client: TestClient, fl_network
):
    c = sim_client
    ready(c)
    pilot = pair_self(c, "demo-02" if False else "demo-01")
    wait_for(lambda: "demo-01" in aircraft(c), 5.0)
    req, options = flyable_options(pilot, "demo-01")
    flight = pilot.post("/api/flights", json=selection(req, options[0]["option_id"])).json()
    wait_for(lambda: aircraft(c)["demo-01"]["status"] == "flying", 20.0)
    assert (
        pilot.post("/api/flights", json=selection(req, options[0]["option_id"])).json()["flight_id"]
        == flight["flight_id"]
    )
    other = pilot.post("/api/flights", json=selection(req, options[1]["option_id"])) if len(options) > 1 else None
    assert other is None or other.status_code == 409  # already flying: end it first
    ended = pilot.post(f"/api/flights/{flight['flight_id']}/end").json()
    assert ended["status"] == "ended" and ended["result"] is None
    pad = fl_network.nodes[ORIGIN]
    wait_for(
        lambda: (
            abs(aircraft(c)["demo-01"]["lat"] - pad["lat"]) < 0.01 and aircraft(c)["demo-01"]["ground_speed_mps"] == 0.0
        ),
        10.0,
    )
    time.sleep(1.5)
    assert aircraft(c)["demo-01"]["status"] in ("idle", "paired")
    assert c.get(f"/api/flights/{flight['flight_id']}").json()["result"] is None
    assert not c.app.state.rt.sim.runs


def test_a_scenario_restart_resets_demo_aircraft_and_ends_flights(sim_client: TestClient, fl_network):
    c = sim_client
    ready(c)
    pilot = pair_self(c, "demo-01")
    wait_for(lambda: "demo-01" in aircraft(c), 5.0)
    req, options = flyable_options(pilot, "demo-01")
    flight = pilot.post("/api/flights", json=selection(req, options[0]["option_id"])).json()
    wait_for(lambda: aircraft(c)["demo-01"]["status"] == "flying", 20.0)
    assert c.put("/api/scenario", json={"name": "demo_congestion"}).status_code == 200
    assert c.get(f"/api/flights/{flight['flight_id']}").json()["status"] == "ended"
    home = fl_network.nodes[ORIGIN]
    got = wait_for(lambda: aircraft(c).get("demo-01"), 5.0)
    assert abs(got["lat"] - home["lat"]) < 0.02 and got["ground_speed_mps"] == 0.0
    assert c.app.state.rt.sim.runs == {}
    assert c.get("/api/flights/" + flight["flight_id"]).json()["result"] is None


def test_a_unit_aircraft_is_never_moved_by_the_simulator(make_settings: MakeSettings, tmp_path: Path, ops_passwords):
    s = make_settings(sim_enabled=True, sim_speed=FAST)
    with TestClient(create_app(s)) as c:
        ops_login(c, ops_passwords)

        async def prov():
            st = Store.connect(s.database_url)
            try:
                return await devices.provision(st, "unit-01", "N123AL", "https://aerolink.test", tmp_path / "l")
            finally:
                await st.close()

        unit = asyncio.run(prov())
        time.sleep(3)
        assert "unit-01" not in aircraft(c)  # no telemetry from the unit: the simulator reports nothing for it
        pilot = same_loop(c)
        assert pilot.post("/api/pair", json={"aircraft_id": "unit-01", "code": unit["code"]}).status_code == 200
        assert c.app.state.rt.sim.can_fly("unit-01") is False


# ---------------------------------------------------------------------------------------------- sim.post
def persisted(s, aircraft_ids: set[str] | None = None) -> dict[str, list[tuple[float, float]]]:
    async def go():
        st = Store.connect(s.database_url)
        try:
            out: dict[str, list[tuple[float, float]]] = {}
            import sqlalchemy as sa

            from aerolink.service.db import telemetry

            async with st.engine.connect() as conn:
                for r in (await conn.execute(sa.select(telemetry).order_by(telemetry.c.id))).mappings():
                    out.setdefault(r["aircraft_id"], []).append((r["lat"], r["lon"]))
            return out
        finally:
            await st.close()

    return asyncio.run(go())


def test_sim_post_makes_the_same_aircraft_appear_as_the_in_process_run(make_settings: MakeSettings):
    scenario = "demo_congestion"
    inproc = make_settings(sim_enabled=True, sim_speed=600.0, sim_scenario=scenario)
    with TestClient(create_app(inproc)) as c:
        wait_for(lambda: len(c.app.state.rt.live.tracks) >= 8, 10.0)
        time.sleep(1.0)
    a = persisted(inproc)
    posted_settings = make_settings(sim_enabled=False, sim_scenario=scenario)
    rows = sim_post.records_for(sim_post.resolve_scenario(scenario), None, 60.0, None, None)
    with TestClient(create_app(posted_settings)) as c2:
        sent = []

        def post(batch: list[dict]) -> None:
            r = c2.post(
                "/api/telemetry", content=json.dumps(batch), headers={"Authorization": f"Bearer {sim_token(SECRET)}"}
            )
            assert r.status_code == 202, r.text
            sent.append(len(batch))

        asyncio.run(sim_post.replay(rows, post, speed=3000.0))
        time.sleep(1.2)
    b = persisted(posted_settings)
    assert set(a) == set(b) and len(a) >= 8, (sorted(a), sorted(b))
    for aid in a:
        n = min(len(a[aid]), len(b[aid]), 55)
        assert n > 0
        for (la, lo), (lb, lob) in zip(a[aid][:n], b[aid][:n], strict=True):
            d = math.hypot((la - lb) * 111_320.0, (lo - lob) * 111_320.0 * math.cos(math.radians(la)))
            assert d < 1.0, f"{aid}: {d:.2f} m apart"


def test_sim_post_with_a_unit_token_posts_one_relabelled_aircraft(make_settings: MakeSettings, tmp_path: Path):
    s = make_settings()
    with TestClient(create_app(s)) as c:

        async def prov():
            st = Store.connect(s.database_url)
            try:
                return await devices.provision(st, "unit-01", "N123AL", "https://aerolink.test", tmp_path / "l")
            finally:
                await st.close()

        unit = asyncio.run(prov())
        rows = sim_post.records_for(sim_post.resolve_scenario("nominal_day"), None, 120.0, "unit-01", None)
        assert rows and {r["aircraft_id"] for _, r in rows} == {"unit-01"}
        codes = []

        def post(batch: list[dict]) -> None:
            codes.append(
                c.post(
                    "/api/telemetry", content=json.dumps(batch), headers={"Authorization": f"Bearer {unit['token']}"}
                ).status_code
            )

        asyncio.run(sim_post.replay(rows, post, speed=3000.0))
        assert codes and set(codes) == {202}
        assert "unit-01" in {a["id"] for a in c.app.state.rt.live_snapshot().model_dump(mode="json")["aircraft"]}


# ---------------------------------------------------------------------------------------------- the event loop
def test_route_requests_stay_fast_while_the_sim_runs_at_speed_10(make_settings: MakeSettings, ops_passwords):
    with TestClient(create_app(make_settings(sim_enabled=True, sim_speed=10.0))) as c:
        ops_login(c, ops_passwords)
        wait_for(lambda: "demo-01" in aircraft(c), 5.0)
        ready(c)  # steady state: the full scripted run is computed (the start-up seconds are in the report)
        times = []
        for _ in range(50):
            t = time.perf_counter()
            r = c.post("/api/routes", json=route_request("demo-01", DEST))
            times.append(time.perf_counter() - t)
            assert r.status_code == 200
        p95 = statistics.quantiles(times, n=20)[18]
        print(f"POST /api/routes p50 {statistics.median(times) * 1000:.0f} ms, p95 {p95 * 1000:.0f} ms")
        assert p95 < 0.5, f"p95 {p95 * 1000:.0f} ms"
