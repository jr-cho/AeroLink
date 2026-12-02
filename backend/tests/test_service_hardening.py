"""EPIC-09, demo-protecting hardening: input validation with clean errors, no secrets in logs, restart recovery,
a demo flight that fails safely. (The backup note is checked by hand: see .work/tests/EPIC-09-TESTS.md.)"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest
from conftest import MakeSettings, ops_login, portal_of
from fastapi.testclient import TestClient
from helpers import route_request, same_loop, selection, tel
from test_service_api import SECRET, SIM, node_pos, park, pilot_of
from test_service_sim import FAST, ORIGIN, aircraft, flyable_options, pair_self, ready, wait_for

from aerolink import contracts as c
from aerolink.network import Network
from aerolink.service import devices
from aerolink.service.app import create_app
from aerolink.service.store import Store
from aerolink.sim import demo_flight


def shape_ok(r) -> dict:
    """Every error body is ``{detail: {error, message}}``, and never carries a stack trace."""
    body = r.json()
    d = body["detail"]
    assert isinstance(d, dict) and isinstance(d["error"], str) and isinstance(d["message"], str), body
    assert "Traceback" not in r.text and 'File "' not in r.text
    return d


@pytest.fixture
def ops(client: TestClient, ops_passwords: dict[str, str]) -> TestClient:
    ops_login(client, ops_passwords)
    return client


# ------------------------------------------------------------------------------------- item 1: telemetry rules
def send(client: TestClient, rec: dict):
    return client.post("/api/telemetry", content=json.dumps(rec), headers=SIM)


def test_telemetry_inside_the_network_area_is_accepted(client: TestClient, fl_network: Network):
    lat, lon = node_pos(fl_network, "ev-orl")
    assert send(client, tel("sim-p01", lat, lon)).status_code == 202


def test_telemetry_outside_the_network_area_is_422(client: TestClient):
    r = send(client, tel("sim-p01", 40.7, -74.0))  # New York
    assert r.status_code == 422
    d = shape_ok(r)
    assert d["error"] == "invalid_telemetry" and "outside" in d["message"]
    assert d["errors"][0]["loc"] == ["0", "lat/lon"]


def test_telemetry_just_past_the_margin_is_422_and_just_inside_is_accepted(client: TestClient):
    from aerolink.service.api import network_bbox

    lo_lat, lo_lon, hi_lat, hi_lon = network_bbox(client.app.state.rt)
    assert send(client, tel("sim-p01", hi_lat - 0.001, hi_lon - 0.001)).status_code == 202
    assert send(client, tel("sim-p02", hi_lat + 0.01, (lo_lon + hi_lon) / 2)).status_code == 422
    assert send(client, tel("sim-p03", (lo_lat + hi_lat) / 2, lo_lon - 0.01)).status_code == 422


def test_a_telemetry_timestamp_older_than_5_minutes_is_422(client: TestClient):
    now = datetime.now(UTC)
    assert send(client, tel("sim-p01", at=now - timedelta(minutes=4, seconds=50))).status_code == 202
    r = send(client, tel("sim-p02", at=now - timedelta(minutes=5, seconds=10)))
    assert r.status_code == 422 and "5 minutes old" in shape_ok(r)["message"]


def test_a_telemetry_timestamp_more_than_30_seconds_ahead_is_422(client: TestClient):
    now = datetime.now(UTC)
    assert send(client, tel("sim-p01", at=now + timedelta(seconds=15))).status_code == 202
    r = send(client, tel("sim-p02", at=now + timedelta(seconds=45)))
    assert r.status_code == 422 and "30 seconds ahead" in shape_ok(r)["message"]


@pytest.mark.parametrize(
    "field,value",
    [("ground_speed_mps", 151.0), ("ground_speed_mps", -1.0), ("heading_deg", 360.0), ("heading_deg", -0.5)],
)
def test_an_impossible_speed_or_heading_is_422(client: TestClient, field: str, value: float):
    rec = tel("sim-p01") | {field: value}
    r = send(client, rec)
    assert r.status_code == 422
    d = shape_ok(r)
    assert d["error"] == "invalid_telemetry" and d["errors"]


def test_a_non_finite_number_is_422(client: TestClient):
    r = client.post("/api/telemetry", content=json.dumps(tel("sim-p01", lat=float("nan"))), headers=SIM)
    assert r.status_code == 422 and shape_ok(r)["error"] == "invalid_telemetry"


def test_one_bad_record_rejects_the_whole_batch(client: TestClient, fl_network: Network):
    lat, lon = node_pos(fl_network, "ev-orl")
    r = client.post(
        "/api/telemetry", content=json.dumps([tel("sim-p01", lat, lon), tel("sim-p02", 0.0, 0.0)]), headers=SIM
    )
    assert r.status_code == 422 and shape_ok(r)["errors"][0]["loc"][0] == "1"
    assert "sim-p01" not in {a["id"] for a in client.app.state.rt.live_snapshot().model_dump()["aircraft"]}


# ------------------------------------------------------------------------------------- item 1: route rules
def test_a_route_to_an_unknown_site_is_422(ops: TestClient, fl_network: Network):
    park(ops, "demo-01", "ev-lal", fl_network)
    r = ops.post("/api/routes", json=route_request("demo-01", "ev-nowhere"))
    assert r.status_code == 422 and shape_ok(r)["error"] == "unknown_site"


def test_a_route_to_a_site_that_is_not_a_destination_is_422(ops: TestClient, fl_network: Network):
    park(ops, "demo-01", "ev-lal", fl_network)
    r = ops.post("/api/routes", json=route_request("demo-01", "wp-lakeland"))
    assert r.status_code == 422 and shape_ok(r)["error"] == "not_a_destination"


def test_a_route_from_a_site_to_itself_is_422(ops: TestClient, fl_network: Network):
    park(ops, "demo-01", "ev-lal", fl_network)
    r = ops.post("/api/routes", json=route_request("demo-01", "ev-lal"))
    assert r.status_code == 422 and shape_ok(r)["error"] == "same_origin_destination"


# ------------------------------------------------------------------------------------- item 1: every error body
def test_every_kind_of_error_has_the_same_shape(ops: TestClient, client: TestClient):
    anon = same_loop(client)
    cases = [
        (anon.get("/api/state"), 401),  # no session
        (ops.get("/api/nope"), 404),  # no such path
        (ops.get("/api/flights/not-a-uuid"), 404),
        (ops.get("/api/telemetry"), 405),  # wrong method
        (ops.post("/api/auth/ack", json={}), 422),  # FastAPI's own body validation
        (ops.post("/api/routes", content="{"), 422),
        (ops.post("/api/routes", json=route_request("nobody-9", "ev-orl")), 404),
        (anon.post("/api/telemetry", content="{}"), 401),
        (anon.post("/api/pair", json={"aircraft_id": "demo-01", "code": "WRONG-CODE"}), 401),
    ]
    for r, status in cases:
        assert r.status_code == status, (r.request.url, r.text)
        shape_ok(r)


def test_an_unexpected_exception_is_a_500_without_a_stack_trace(make_settings: MakeSettings):
    app = create_app(make_settings())

    @app.get("/boom")
    async def boom() -> None:
        raise RuntimeError("secret detail /srv/app/file.py")

    with TestClient(app, raise_server_exceptions=False) as c_:
        r = c_.get("/boom")
        assert r.status_code == 500
        d = shape_ok(r)
        assert d["error"] == "internal_error" and "secret detail" not in r.text
        assert c_.get("/healthz").json() == {"ok": True}  # the service keeps serving


# ------------------------------------------------------------------------------------- item 2: logs
def test_logs_never_contain_passwords_hashes_codes_tokens_or_credentials_headers(
    make_settings: MakeSettings, ops_passwords: dict[str, str], ops_hashes: dict[str, str], tmp_path: Path, caplog
):
    caplog.set_level(logging.DEBUG)  # the most talkative level (LOG_LEVEL=debug), every logger
    s = make_settings()
    wrong = "wrong-" + uuid4().hex
    with TestClient(create_app(s)) as c_:
        bad = c_.post("/api/auth/login", json={"username": "Admin", "password": wrong})
        assert bad.status_code == 401
        ops_login(c_, ops_passwords)
        session_cookie = c_.cookies.get("aerolink_ops")
        assert session_cookie

        async def prov():
            st = Store.connect(s.database_url)
            try:
                return await devices.provision(st, "unit-01", "N123AL", "https://aerolink.test", tmp_path / "l")
            finally:
                await st.close()

        unit = asyncio.run(prov())
        code = devices.demo_code(SECRET, "demo-01")
        pilot = same_loop(c_)
        assert pilot.post("/api/pair", json={"aircraft_id": "demo-01", "code": code}).status_code == 200
        assert pilot.post("/api/pair", json={"aircraft_id": "demo-02", "code": "WRONGCODE0"}).status_code == 401
        pilot_cookie = pilot.cookies.get("aerolink_pilot")
        hdr = {"Authorization": f"Bearer {unit['token']}"}
        lat, lon = 28.0395, -81.9498
        ok = c_.post("/api/telemetry", content=json.dumps(tel("unit-01", lat, lon)), headers=hdr)
        assert ok.status_code == 202
        assert c_.post("/api/telemetry", content=json.dumps(tel("unit-01", 0.0, 0.0)), headers=hdr).status_code == 422
        assert (
            c_.post(
                "/api/telemetry", content="{}", headers={"Authorization": "Bearer badtoken-" + uuid4().hex}
            ).status_code
            == 401
        )
        c_.get("/api/aircraft")  # the pairing URLs (with codes) are in this answer, not in the log
        c_.post("/api/aircraft/demo-01/rotate-code")
        c_.get("/api/state", headers={"Cookie": "x=1"})
    log_text = caplog.text
    assert "Ops login: Admin" in log_text  # the capture works
    secrets_ = {
        "the wrong password": wrong,
        "the Admin password": ops_passwords["Admin"],
        "the Judge password": ops_passwords["Judge"],
        "the Admin hash": ops_hashes["Admin"],
        "the Judge hash": ops_hashes["Judge"],
        "the Admin hash body": ops_hashes["Admin"].split(":")[-1],
        "a demo pairing code": code,
        "a unit's pairing code": unit["code"],
        "a unit's device token": unit["token"],
        "the token digest": devices.token_digest(unit["token"]),
        "the Ops session cookie": session_cookie,
        "the pilot session cookie": pilot_cookie,
        "the pairing secret": SECRET,
    }
    for name, value in secrets_.items():
        assert value and value not in log_text, f"{name} is in the log"
    assert not re.search(r"authorization|cookie|bearer", log_text, re.IGNORECASE)


# ------------------------------------------------------------------------------------- item 3: restart recovery
def test_after_a_restart_stale_flights_are_ended_with_reason_restart(
    make_settings: MakeSettings, ops_passwords, fl_network: Network, caplog
):
    """No simulator: a demo aircraft's flight in the air and a scripted flight are ended (a unit's flight goes on:
    ``test_service_api.test_a_planned_flight_survives_a_restart_on_the_same_database``)."""
    s = make_settings()
    ids: dict[str, str] = {}
    with TestClient(create_app(s)) as c_:
        ops_login(c_, ops_passwords)
        park(c_, "demo-01", "ev-lal", fl_network)
        pilot = pilot_of(c_, "demo-01")
        req = route_request("demo-01", "ev-orl")
        resp = pilot.post("/api/routes", json=req).json()
        option = c.RouteOption.model_validate(resp["options"][0], strict=False)
        rt = c_.app.state.rt
        for kind, aid, source in (("demo", "demo-01", "pilot"), ("sim", "sim-p01", "sim")):
            row = portal_of(c_).call(
                lambda aid=aid, source=source: rt.add_flight(
                    aircraft_id=aid,
                    source=source,
                    request_id=str(uuid4()),
                    option=option,
                    departure_s=time.time(),
                    status="flying",
                )
            )
            ids[kind] = row["flight_id"]
        assert len(rt.active_flights()) == 2
    caplog.set_level(logging.INFO)
    with TestClient(create_app(s)) as c2:
        ops_login(c2, ops_passwords)
        for fid in ids.values():
            assert c2.get(f"/api/flights/{fid}").json()["status"] == "ended"
        assert c2.app.state.rt.active_flights() == []
    assert sum("reason=restart" in r.getMessage() for r in caplog.records) == 2


def test_after_a_restart_the_sim_resumes_and_a_flying_demo_aircraft_is_idle_at_home(
    make_settings: MakeSettings, ops_passwords, fl_network: Network, caplog
):
    s = make_settings(sim_enabled=True, sim_speed=FAST)
    with TestClient(create_app(s)) as c1:
        ops_login(c1, ops_passwords)
        ready(c1)
        pilot = pair_self(c1, "demo-01")
        wait_for(lambda: "demo-01" in aircraft(c1), 5.0)
        req, options = flyable_options(pilot, "demo-01")
        flight = pilot.post("/api/flights", json=selection(req, options[0]["option_id"])).json()
        wait_for(lambda: aircraft(c1)["demo-01"]["status"] == "flying", 20.0)
        wait_for(lambda: (a := aircraft(c1)["demo-01"])["ground_speed_mps"] > 5.0 and a, 20.0)
    # the process stops here (the lifespan exits); the same SQLite file is opened by a new one
    caplog.set_level(logging.INFO)
    with TestClient(create_app(s)) as c2:
        ops_login(c2, ops_passwords)
        assert c2.get("/readyz").json()["sim"]["state"] in ("starting", "running")
        wait_for(lambda: c2.get("/readyz").json()["sim"]["state"] == "running", 20.0)
        got = c2.get(f"/api/flights/{flight['flight_id']}").json()
        assert got["status"] == "ended" and got["result"] is None
        assert c2.app.state.rt.sim.runs == {}
        home = fl_network.nodes[ORIGIN]
        parked = wait_for(lambda: aircraft(c2).get("demo-01"), 10.0)
        assert abs(parked["lat"] - home["lat"]) < 0.02 and abs(parked["lon"] - home["lon"]) < 0.02
        assert parked["ground_speed_mps"] == 0.0 and parked["status"] in ("idle", "paired")
        wait_for(lambda: len(aircraft(c2)) >= 8, 20.0)  # the scripted aircraft are back
        # and the socket delivers snapshots to a client that reconnects
        with c2.websocket_connect("/ws/live") as ws:
            assert ws.receive_json()["type"] == "snapshot"
        # the pilot's screen session survived in SQLite: the pilot can fly again
        pilot2 = same_loop(c2)
        assert (
            pilot2.post(
                "/api/pair", json={"aircraft_id": "demo-01", "code": devices.demo_code(SECRET, "demo-01")}
            ).status_code
            == 200
        )
    assert any("reason=restart" in r.getMessage() and flight["flight_id"] in r.getMessage() for r in caplog.records)


# ------------------------------------------------------------------------------------- item 4: the judge's flight
@pytest.fixture
def flying_ready(make_settings: MakeSettings, ops_passwords):
    with TestClient(create_app(make_settings(sim_enabled=True, sim_speed=FAST))) as c_:
        ops_login(c_, ops_passwords)
        ready(c_)
        pilot = pair_self(c_, "demo-01")
        wait_for(lambda: "demo-01" in aircraft(c_), 5.0)
        req, options = flyable_options(pilot, "demo-01")
        yield c_, pilot, req, options


def test_a_simulation_that_raises_is_a_503_and_the_aircraft_stays_idle(flying_ready, monkeypatch, caplog):
    c_, pilot, req, options = flying_ready

    def broken(*_a, **_k):
        raise ValueError("boom inside the simulator")

    monkeypatch.setattr("aerolink.service.sim_driver.fly_demo", broken)
    r = pilot.post("/api/flights", json=selection(req, options[0]["option_id"]))
    assert r.status_code == 503 and shape_ok(r)["error"] == "demo_flight_unavailable"
    assert "boom" not in r.text
    rt = c_.app.state.rt
    assert rt.active_flight_of("demo-01") is None and rt.sim.runs == {}
    assert (
        aircraft(c_)["demo-01"]["status"] in ("idle", "paired") and aircraft(c_)["demo-01"]["ground_speed_mps"] == 0.0
    )
    assert c_.get("/readyz").json()["demo_flight_failures"] == 1
    assert any("demo flight of demo-01 failed" in r.getMessage() for r in caplog.records)
    # the API keeps serving, and the next try works once the simulator does
    assert c_.get("/api/state").status_code == 200
    monkeypatch.undo()
    assert pilot.post("/api/flights", json=selection(req, options[0]["option_id"])).status_code == 201


def test_a_simulation_that_takes_over_the_limit_is_a_503_and_the_aircraft_stays_idle(flying_ready, monkeypatch):
    c_, pilot, req, options = flying_ready

    def slow(*_a, **_k):  # a simulation that outlives the limit (it is abandoned: its result would be dropped)
        time.sleep(1.5)
        raise AssertionError("not reached by the request")

    monkeypatch.setattr("aerolink.service.sim_driver.fly_demo", slow)
    monkeypatch.setattr(demo_flight, "DEMO_FLIGHT_TIMEOUT_S", 0.3)
    # post from the long-lived client: a one-shot TestClient joins the abandoned worker thread when it closes
    c_.cookies.set("aerolink_pilot", pilot.cookies.get("aerolink_pilot"))
    t = time.monotonic()
    r = c_.post("/api/flights", json=selection(req, options[0]["option_id"]))
    assert r.status_code == 503 and shape_ok(r)["error"] == "demo_flight_unavailable"
    assert time.monotonic() - t < 1.4  # answered at the limit, not when the thread finished
    rt = c_.app.state.rt
    assert rt.active_flight_of("demo-01") is None and rt.sim.runs == {} and "demo-01" not in rt.sim.taken
    assert c_.get("/readyz").json()["demo_flight_failures"] == 1
    assert c_.get("/healthz").json() == {"ok": True}


def test_the_limit_is_10_seconds():
    assert demo_flight.DEMO_FLIGHT_TIMEOUT_S == 10.0


def test_a_second_flight_for_an_aircraft_that_is_flying_is_409(flying_ready):
    c_, pilot, req, options = flying_ready
    assert pilot.post("/api/flights", json=selection(req, options[0]["option_id"])).status_code == 201
    wait_for(lambda: aircraft(c_)["demo-01"]["status"] == "flying", 20.0)
    # a new route request, then a selection of it
    req2 = route_request("demo-01", "ev-orl")
    resp2 = pilot.post("/api/routes", json=req2)
    # while flying the aircraft's position node is its last fix: any answer is fine as long as a selection is refused
    if resp2.status_code == 200 and resp2.json().get("options"):
        r = pilot.post("/api/flights", json=selection(req2, resp2.json()["options"][0]["option_id"]))
        assert r.status_code == 409 and shape_ok(r)["error"] == "already_flying"
    # a different option of the first request is refused too
    if len(options) > 1:
        r = pilot.post("/api/flights", json=selection(req, options[1]["option_id"]))
        assert r.status_code == 409 and shape_ok(r)["error"] == "already_flying"
    assert len(c_.app.state.rt.sim.runs) == 1
