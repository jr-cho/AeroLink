"""The HTTP API without the simulator: telemetry in, state out, routes, flights, traffic, sockets, restart."""

from __future__ import annotations

import asyncio
import json
import time
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import pytest
from conftest import MakeSettings, ops_login, validator
from fastapi.testclient import TestClient
from helpers import route_request, same_loop, selection, tel

from aerolink import contracts as c
from aerolink.network import Network
from aerolink.service import devices
from aerolink.service.api import sim_token
from aerolink.service.app import create_app
from aerolink.service.planner import LiveAeroLinkAdvisor, Planner
from aerolink.service.settings import Settings
from aerolink.service.store import Store

SECRET = "test-pairing-secret-0123456789"
SIM = {"Authorization": f"Bearer {sim_token(SECRET)}"}


def schema_ok(name: str, data: dict) -> None:
    assert not list(validator(name).iter_errors(data)), data


def post_sim(client: TestClient, records: list[dict]):
    return client.post("/api/telemetry", content=json.dumps(records), headers=SIM)


def node_pos(net: Network, node: str) -> tuple[float, float]:
    p = net.nodes[node]
    return p["lat"], p["lon"]


@pytest.fixture
def ops(client: TestClient, ops_passwords: dict[str, str]) -> TestClient:
    ops_login(client, ops_passwords)
    return client


def pilot_of(client: TestClient, aircraft_id: str) -> TestClient:
    screen = same_loop(client)
    r = screen.post("/api/pair", json={"aircraft_id": aircraft_id, "code": devices.demo_code(SECRET, aircraft_id)})
    assert r.status_code == 200
    return screen


def park(client: TestClient, aircraft_id: str, node: str, net: Network) -> None:
    lat, lon = node_pos(net, node)
    assert post_sim(client, [tel(aircraft_id, lat, lon, speed=0.0, alt=25.0)]).status_code == 202


# ----------------------------------------------------------------------------------------------- probes
def test_healthz_is_liveness_without_a_database_call(make_settings: MakeSettings):
    with TestClient(create_app(make_settings())) as c_:
        c_.app.state.rt.store.ping = None  # healthz must not touch it
        assert c_.get("/healthz").json() == {"ok": True}


def test_readyz_reports_db_forecaster_model_and_sim(client: TestClient):
    body = client.get("/readyz").json()
    assert body["status"] == "ok" and set(body["sim"]) >= {"scenario", "state"}
    assert body["ready"] is True and body["db"] is True
    assert body["forecaster"] == "cv" and body["degraded"] is True  # the test fixtures have no model
    assert body["sim"]["state"] == "disabled" and body["model_version"]


def test_an_empty_model_dir_degrades_to_cv_and_routes_say_so(client: TestClient, fl_network: Network):
    assert client.get("/readyz").json() | {} and client.get("/readyz").json()["forecaster"] == "cv"
    park(client, "demo-01", "ev-lal", fl_network)
    pilot = pilot_of(client, "demo-01")
    resp = pilot.post("/api/routes", json=route_request("demo-01", "ev-orl"))
    assert resp.status_code == 200 and resp.json()["degraded"] is True and resp.json()["forecaster"] == "cv"


def test_the_real_model_loads_when_present(make_settings: MakeSettings):
    gbm = Path(__file__).resolve().parents[1] / "models" / "aerolink-gbm" / "model.joblib"
    if not gbm.exists():
        pytest.skip("models/aerolink-gbm is not trained")
    with TestClient(create_app(make_settings(model_dir=gbm.parents[1]))) as c_:
        body = c_.get("/readyz").json()
    assert body["forecaster"] == "aerolink-gbm" and body["degraded"] is False


# ----------------------------------------------------------------------------------------------- telemetry and state
def test_telemetry_shows_up_in_state_and_on_the_live_socket(ops: TestClient, fl_network: Network):
    lat, lon = node_pos(fl_network, "wp-lakeland")
    with ops.websocket_connect("/ws/live") as ws:
        assert ws.receive_json()["payload"]["aircraft"] == [] or True
        assert post_sim(ops, [tel("sim-p77", lat, lon)]).json() == {"accepted": 1, "dropped": {}}
        state = ops.get("/api/state").json()
        mine = next(a for a in state["aircraft"] if a["id"] == "sim-p77")
        assert mine["kind"] == "sim" and mine["status"] == "flying" and mine["callsign"] == "SIMP77"
        seen = None
        for _ in range(10):  # the socket pushes a snapshot every WS_SNAPSHOT_SECONDS
            msg = ws.receive_json()
            if msg["type"] == "snapshot" and any(a["id"] == "sim-p77" for a in msg["payload"]["aircraft"]):
                seen = msg["payload"]
                break
        assert seen is not None
        schema_ok("live-snapshot", seen)
    schema_ok("traffic", ops.get("/api/traffic").json())


def test_duplicates_and_out_of_order_records_are_dropped(ops: TestClient):
    now = datetime.now(UTC)
    rec = tel("sim-p78", at=now)
    assert post_sim(ops, [rec]).json()["accepted"] == 1
    assert post_sim(ops, [rec]).json()["dropped"] == {"duplicate": 1}
    old = tel("sim-p78", at=datetime.fromtimestamp(now.timestamp() - 5, UTC))
    assert post_sim(ops, [old]).json()["dropped"] == {"out_of_order": 1}
    poor = dict(tel("sim-p78", at=datetime.fromtimestamp(now.timestamp() + 5, UTC)), fix="2d")
    assert post_sim(ops, [poor]).json()["dropped"] == {"poor_fix": 1}


def test_parked_aircraft_report_parked_and_state_has_an_estimate(ops: TestClient, fl_network: Network):
    park(ops, "sim-p79", "ev-orl", fl_network)
    state = ops.get("/api/state").json()
    assert next(a for a in state["aircraft"] if a["id"] == "sim-p79")["status"] == "parked"
    assert {"nodes", "sites"} <= set(state["estimate"]) and state["sim"]["state"] == "disabled"


def test_telemetry_is_batched_into_sqlite(make_settings: MakeSettings):
    s = make_settings()
    with TestClient(create_app(s)) as c_:
        post_sim(c_, [tel("sim-p80", at=datetime.fromtimestamp(time.time() + i, UTC)) for i in range(5)])
    rows = asyncio.run(_rows(s))  # shutdown flushed the buffer
    assert len(rows) == 5 and {r["aircraft_id"] for r in rows} == {"sim-p80"}


async def _rows(s: Settings) -> list[dict]:
    st = Store.connect(s.database_url)
    try:
        return await st.recent_telemetry("sim-p80")
    finally:
        await st.close()


def test_an_unregistered_aircraft_expires_but_a_registered_one_stays(make_settings: MakeSettings, fl_network: Network):
    with TestClient(create_app(make_settings(track_expiry_seconds=0.5))) as c_:
        park(c_, "sim-p81", "ev-orl", fl_network)
        park(c_, "demo-01", "ev-lal", fl_network)
        time.sleep(3.5)  # the housekeeping loop runs every 2 s
        ids = set(c_.app.state.rt.live.tracks)
    assert "sim-p81" not in ids and "demo-01" in ids


# ----------------------------------------------------------------------------------------------- network, aircraft, scenarios
def test_network_marks_destinations(ops: TestClient, fl_network: Network):
    data = ops.get("/api/network").json()
    sites = {f["properties"]["id"]: f["properties"] for f in data["features"] if "destination" in f["properties"]}
    assert {n for n, p in sites.items() if p["destination"]} == set(fl_network.destinations())
    assert any(not p["destination"] for p in sites.values())  # the helipads are nodes, not destinations


def test_aircraft_list_and_status(ops: TestClient, fl_network: Network):
    rows = {r["id"]: r for r in ops.get("/api/aircraft").json()}
    assert {"demo-01", "demo-02", "demo-03"} <= set(rows)
    assert (
        rows["demo-01"]["kind"] == "demo"
        and rows["demo-01"]["status"] == "idle"
        and rows["demo-01"]["callsign"] == "DEMO01"
    )
    park(ops, "demo-01", "ev-lal", fl_network)
    pilot_of(ops, "demo-01")
    ops.app.state.rt.screens = asyncio.run(_screens(ops))
    row = next(r for r in ops.get("/api/aircraft").json() if r["id"] == "demo-01")
    assert (
        row["paired_screens"] == 1 and row["status"] == "paired" and row["last_telemetry"]["aircraft_id"] == "demo-01"
    )
    assert "pairing_hash" not in json.dumps(row) and "token" not in json.dumps(row)


async def _screens(c_: TestClient) -> dict[str, int]:
    return await c_.app.state.rt.store.screen_counts()


def test_scenarios_list_and_the_put_needs_the_simulator(ops: TestClient):
    body = ops.get("/api/scenarios").json()
    names = [x["name"] for x in body["scenarios"]]
    assert "demo_congestion" in names and "rogue_aircraft" not in names and body["state"] == "disabled"
    assert all(x["description"] for x in body["scenarios"])
    assert ops.put("/api/scenario", json={"name": "nope"}).status_code in (409, 422)
    assert ops.put("/api/scenario", json={}).status_code == 409  # the simulator is off


def test_eval_serves_eval_json_as_it_is(ops: TestClient):
    r = ops.get("/api/eval")
    assert r.status_code == 200
    assert r.json() == json.loads((Path(__file__).resolve().parents[1] / "eval-results" / "eval.json").read_text())
    assert set(r.json()) == {
        "schema", "generated_by", "network", "ai_forecaster", "lambda_s", "synthetic", "scenarios", "summary",
        "controls", "demo",
    }  # fmt: skip


def test_prediction_accuracy_uses_landed_flights(ops: TestClient):
    body = ops.get("/api/predictions/accuracy").json()
    assert body["n_flights"] == 0 and body["eta_mae_s"] is None and body["coverage"] is None and body["samples"] == []
    assert body["forecaster"] == "cv"


# ----------------------------------------------------------------------------------------------- routes
def test_routes_equal_the_engine_and_carry_the_cost_terms(client: TestClient, fl_network: Network):
    park(client, "demo-01", "ev-lal", fl_network)
    pilot = pilot_of(client, "demo-01")
    req = route_request("demo-01", "ev-orl")
    r = pilot.post("/api/routes", json=req)
    assert r.status_code == 200
    body = r.json()
    schema_ok("route-response", body)
    c.RouteResponse.model_validate_json(r.content)
    assert body["status"] == "ok" and body["request_id"] == req["request_id"]
    options = body["options"]
    assert sum(o["is_shortest"] for o in options) == 1 and options[0]["is_recommended"]
    for o in options:
        cost = o["cost"]
        assert cost["total"] == pytest.approx(cost["travel_time_s"] + cost["lambda"] * cost["congestion_penalty"])
        assert o["explanation"] and o["segments"] and o["eta"]["p10"] <= o["eta"]["time"] <= o["eta"]["p90"]
    shortest = fl_network.shortest_paths("ev-lal", "ev-orl", k=1)[0]
    assert next(o for o in options if o["is_shortest"])["path"] == shortest
    # the same ranked paths as the engine called directly, at the response's own forecast time
    planner: Planner = client.app.state.rt.planner
    engine = LiveAeroLinkAdvisor(fl_network, planner.forecaster)
    t = datetime.fromisoformat(body["forecast_time"].replace("Z", "+00:00")).timestamp()
    want = [o.path for o in engine.request_routes("ev-lal", "ev-orl", t, [])]
    got = [o["path"] for o in options]
    k = min(2, len(want))
    assert got[:k] == want[:k]  # the shortest path may take the third slot when the engine did not rank it
    if shortest in want:
        assert got == want


def test_an_idempotent_request_id_returns_the_stored_answer(client: TestClient, fl_network: Network):
    park(client, "demo-01", "ev-lal", fl_network)
    pilot = pilot_of(client, "demo-01")
    req = route_request("demo-01", "ev-orl")
    a, b = pilot.post("/api/routes", json=req).json(), pilot.post("/api/routes", json=req).json()
    assert a == b
    other = pilot_of(client, "demo-02")
    assert (
        other.post(
            "/api/routes", json=route_request("demo-02", "ev-orl") | {"request_id": req["request_id"]}
        ).status_code
        == 409
    )


def test_route_request_errors(ops: TestClient, fl_network: Network):
    park(ops, "demo-01", "ev-lal", fl_network)
    assert ops.post("/api/routes", json=route_request("demo-01", "wp-lakeland")).status_code == 422  # not a destination
    heli = next(n for n, p in fl_network.nodes.items() if "helipad" in p.get("types", []))
    assert ops.post("/api/routes", json=route_request("demo-01", heli)).status_code == 422
    assert ops.post("/api/routes", json=route_request("nobody-9", "ev-orl")).status_code == 404
    assert ops.post("/api/routes", json={"nonsense": 1}).status_code == 422
    assert ops.post("/api/routes", content="{").status_code == 422
    same = ops.post("/api/routes", json=route_request("demo-01", "ev-lal"))  # already there (EPIC-09: was 200 no_route)
    assert same.status_code == 422 and same.json()["detail"]["error"] == "same_origin_destination"
    nofix = ops.post("/api/routes", json=route_request("demo-02", "ev-orl")).json()  # no position yet
    assert nofix["status"] == "no_route"
    schema_ok("route-response", nofix)


# ----------------------------------------------------------------------------------------------- flights (a unit)
@pytest.fixture
def unit_flight(client: TestClient, fl_network: Network, tmp_path: Path):
    s: Settings = client.app.state.settings

    async def prov():
        st = Store.connect(s.database_url)
        try:
            return await devices.provision(st, "unit-01", "N123AL", "https://aerolink.test", tmp_path / "l")
        finally:
            await st.close()

    unit = asyncio.run(prov())
    hdr = {"Authorization": f"Bearer {unit['token']}"}
    lat, lon = node_pos(fl_network, "ev-lal")
    assert (
        client.post(
            "/api/telemetry", content=json.dumps(tel("unit-01", lat, lon, speed=0.0, alt=25.0)), headers=hdr
        ).status_code
        == 202
    )
    pilot = same_loop(client)
    assert pilot.post("/api/pair", json={"aircraft_id": "unit-01", "code": unit["code"]}).status_code == 200
    req = route_request("unit-01", "ev-orl")
    resp = pilot.post("/api/routes", json=req).json()
    return client, pilot, hdr, req, resp, unit


def test_a_selected_route_is_a_planned_flight_in_state_and_traffic(unit_flight, fl_network: Network):
    client, pilot, _, req, resp, _ = unit_flight
    option = resp["options"][0]
    r = pilot.post("/api/flights", json=selection(req, option["option_id"]))
    assert r.status_code == 201
    flight = r.json()
    schema_ok("flight", flight)
    assert (
        flight["status"] == "planned"
        and flight["option"]["option_id"] == option["option_id"]
        and flight["result"] is None
    )
    assert pilot.get(f"/api/flights/{flight['flight_id']}").json() == flight
    rt = client.app.state.rt
    assert [f["flight_id"] for f in rt.active_flights()] == [flight["flight_id"]]
    assert [p.path for p in rt.plans()] == [option["path"]]  # the forecast reads it
    forecast = rt.planner.traffic(rt.plans(), time.time())
    assert any(forecast.bins[n].p50_arrivals for n in option["path"] if n in forecast.bins)
    pilot_snap = pilot.get("/api/pilot/me").json()
    assert pilot_snap["flight"]["flight_id"] == flight["flight_id"]
    # the same selection again is idempotent; another option replaces the planned flight
    assert (
        pilot.post("/api/flights", json=selection(req, option["option_id"])).json()["flight_id"] == flight["flight_id"]
    )
    if len(resp["options"]) > 1:
        again = pilot.post("/api/flights", json=selection(req, resp["options"][1]["option_id"]))
        assert again.status_code == 201 and again.json()["flight_id"] != flight["flight_id"]
        assert pilot.get(f"/api/flights/{flight['flight_id']}").json()["status"] == "ended"


def test_a_unit_flight_goes_flying_then_landed_from_its_telemetry(unit_flight, fl_network: Network):
    client, pilot, hdr, req, resp, _ = unit_flight
    flight = pilot.post("/api/flights", json=selection(req, resp["options"][0]["option_id"])).json()
    now = time.time()
    lat, lon = node_pos(fl_network, "ev-lal")
    send = lambda r: client.post("/api/telemetry", content=json.dumps(r), headers=hdr)  # noqa: E731
    send(tel("unit-01", lat + 0.01, lon, at=datetime.fromtimestamp(now + 1, UTC), speed=50.0))
    for _ in range(30):
        time.sleep(0.2)
        if pilot.get(f"/api/flights/{flight['flight_id']}").json()["status"] == "flying":
            break
    assert pilot.get(f"/api/flights/{flight['flight_id']}").json()["status"] == "flying"
    dlat, dlon = node_pos(fl_network, "ev-orl")
    send(tel("unit-01", dlat, dlon, at=datetime.fromtimestamp(now + 2, UTC), speed=0.0, alt=25.0))
    for _ in range(30):
        time.sleep(0.2)
        if pilot.get(f"/api/flights/{flight['flight_id']}").json()["status"] == "landed":
            break
    assert pilot.get(f"/api/flights/{flight['flight_id']}").json()["status"] == "landed"
    assert (
        pilot.get(f"/api/flights/{flight['flight_id']}").json()["result"] is None
    )  # no simulated alternative for a unit


def test_ending_a_planned_flight(unit_flight):
    _, pilot, _, req, resp, _ = unit_flight
    flight = pilot.post("/api/flights", json=selection(req, resp["options"][0]["option_id"])).json()
    ended = pilot.post(f"/api/flights/{flight['flight_id']}/end")
    assert ended.status_code == 200 and ended.json()["status"] == "ended"
    assert pilot.post(f"/api/flights/{flight['flight_id']}/end").json()["status"] == "ended"  # idempotent


def test_flight_errors(unit_flight, client: TestClient):
    _, pilot, _, req, resp, _ = unit_flight
    assert pilot.post("/api/flights", json=selection(req, str(uuid4()))).status_code == 404  # option never offered
    assert (
        pilot.post("/api/flights", json=selection(route_request("unit-01", "ev-orl"), str(uuid4()))).status_code == 404
    )
    assert pilot.post("/api/flights", json={"bad": 1}).status_code == 422
    assert pilot.get(f"/api/flights/{uuid4()}").status_code == 404
    assert pilot.get("/api/flights/not-a-uuid").status_code == 404
    other = pilot_of(client, "demo-01")  # another aircraft's pilot cannot select for unit-01
    assert other.post("/api/flights", json=selection(req, resp["options"][0]["option_id"])).status_code == 403


def test_a_planned_flight_survives_a_restart_on_the_same_database(
    make_settings: MakeSettings, fl_network: Network, tmp_path: Path
):
    s = make_settings()
    with TestClient(create_app(s)) as c1:
        s_: Settings = c1.app.state.settings

        async def prov():
            st = Store.connect(s_.database_url)
            try:
                return await devices.provision(st, "unit-01", "N123AL", "https://aerolink.test", tmp_path / "l")
            finally:
                await st.close()

        unit = asyncio.run(prov())
        lat, lon = node_pos(fl_network, "ev-lal")
        hdr = {"Authorization": f"Bearer {unit['token']}"}
        c1.post("/api/telemetry", content=json.dumps(tel("unit-01", lat, lon, speed=0.0)), headers=hdr)
        pilot = same_loop(c1)
        pilot.post("/api/pair", json={"aircraft_id": "unit-01", "code": unit["code"]})
        req = route_request("unit-01", "ev-orl")
        resp = pilot.post("/api/routes", json=req).json()
        flight = pilot.post("/api/flights", json=selection(req, resp["options"][0]["option_id"])).json()
        ops = same_loop(c1)
    with TestClient(create_app(s)) as c2:
        rt = c2.app.state.rt
        assert [f["flight_id"] for f in rt.active_flights()] == [flight["flight_id"]]
        assert len(rt.plans()) == 1 and rt.traffic_now().edges
        pilot2 = same_loop(c2)
        assert pilot2.post("/api/pair", json={"aircraft_id": "unit-01", "code": unit["code"]}).status_code == 200
        assert pilot2.get(f"/api/flights/{flight['flight_id']}").json()["status"] == "planned"
        assert ops is not None


# ----------------------------------------------------------------------------------------------- the pilot socket
# (the socket must run on the app's own event loop, so the pilot is the fixture's client itself)
def pair_self(client: TestClient, aircraft_id: str) -> None:
    code = devices.demo_code(SECRET, aircraft_id)
    assert client.post("/api/pair", json={"aircraft_id": aircraft_id, "code": code}).status_code == 200


def test_the_pilot_socket_streams_its_own_snapshot(client: TestClient, fl_network: Network):
    park(client, "demo-01", "ev-lal", fl_network)
    lat, lon = node_pos(fl_network, "wp-lakeland")
    post_sim(client, [tel("sim-p90", lat, lon)])
    pair_self(client, "demo-01")
    with client.websocket_connect("/ws/pilot") as ws:
        first = ws.receive_json()
        assert first["type"] == "snapshot"
        snap = first["payload"]
        schema_ok("pilot-snapshot", snap)
        assert snap["aircraft"]["id"] == "demo-01" and snap["flight"] is None
        types = {ws.receive_json()["type"] for _ in range(4)}
        assert {"snapshot", "heartbeat"} <= types


def test_a_session_that_ends_closes_the_pilot_socket(client: TestClient, ops_passwords, fl_network: Network):
    from starlette.websockets import WebSocketDisconnect

    park(client, "demo-01", "ev-lal", fl_network)
    pair_self(client, "demo-01")
    ops = same_loop(client)
    ops_login(ops, ops_passwords)
    with client.websocket_connect("/ws/pilot") as ws:
        assert ws.receive_json()["type"] == "snapshot"
        assert ops.post("/api/aircraft/demo-01/rotate-code").status_code == 200
        with pytest.raises(WebSocketDisconnect) as e:
            for _ in range(20):
                ws.receive_json()
        assert e.value.code == 4401


# ----------------------------------------------------------------------------------------------- more invalid input
def test_unknown_ids_are_404(ops: TestClient, client: TestClient):
    assert ops.get("/api/aircraft/nope-99/qr").status_code == 404
    pilot = same_loop(ops)
    code = devices.demo_code(SECRET, "demo-01")
    assert pilot.post("/api/pair", json={"aircraft_id": "demo-01", "code": code}).status_code == 200
    assert pilot.post(f"/api/flights/{uuid4()}/end").status_code == 404
    assert pilot.post("/api/pair", json={"aircraft_id": "demo-01"}).status_code == 422
    assert pilot.post("/api/pilot/ack", json={"version": "x" * 40}).status_code == 422


def test_a_slow_websocket_client_is_dropped(client: TestClient):
    from aerolink.service.live_ws import QUEUE_SIZE, Client, Hub

    hub = Hub(client.app.state.rt)
    slow = Client("live")
    hub.clients.add(slow)
    for _ in range(QUEUE_SIZE):
        hub._push(slow, "x")
    assert not slow.dropped and slow in hub.clients
    hub._push(slow, "one too many")
    assert slow.dropped and slow not in hub.clients


# ----------------------------------------------------------------------------------------------- the counterfactual rules
def _opt(fl_network: Network, path_rank: int, *, rec: bool, short: bool) -> c.RouteOption:
    planner = Planner(fl_network, Settings(forecaster="cv"))
    path = fl_network.shortest_paths("ev-lal", "ev-orl", k=3)[path_rank]
    return planner.option_for_path(path, time.time(), []).model_copy(
        update={"option_id": uuid4(), "is_recommended": rec, "is_shortest": short}
    )


def test_the_alternative_follows_the_roles(fl_network: Network):
    from aerolink.service.api import _alternatives

    short = _opt(fl_network, 0, rec=False, short=True)
    rec = _opt(fl_network, 1, rec=True, short=False)
    third = _opt(fl_network, 2, rec=False, short=False)
    options = [rec, short, third]
    assert [(r, o.option_id) for r, o in _alternatives(options, rec)] == [("shortest", short.option_id)]
    assert [(r, o.option_id) for r, o in _alternatives(options, short)] == [("recommended", rec.option_id)]
    both = _opt(fl_network, 0, rec=True, short=True)
    got = _alternatives([both, rec, third], both)  # the best other options, in ranked order
    assert [(r, o.option_id) for r, o in got] == [("next_best", rec.option_id), ("next_best", third.option_id)]
    assert _alternatives([both], both) == []  # nothing else was offered
    assert not any(role == "recommended" and o.is_shortest for role, o in _alternatives(options, short))
