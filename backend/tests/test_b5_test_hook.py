"""B5 part 2: the test-only reroute trigger ``POST /api/ops/test/propose-reroute/{flight_id}``.

It exists only with ``AEROLINK_TEST_HOOKS=1`` (``Settings.test_hooks``), needs an operator login, and runs the real
proposal path (``planner.alternatives`` then ``reroute._insert``) without the congestion gate. Its records say
``trigger: test``.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from conftest import app_state, portal_of
from fastapi.testclient import TestClient
from test_g2_auth import operator_login
from test_service import T0, Clock, route_request, selection, telemetry
from test_u1_reroute import DEV, aio, build, propose

from aerolink.contracts import RouteResponse
from aerolink.network import Network
from aerolink.service import reroute
from aerolink.service.app import create_app
from aerolink.service.settings import Settings
from aerolink.service.store import Store
from aerolink.service.topics import Topic

PATH = "/api/ops/test/propose-reroute/{}"


def make(tmp_path: Path, hooks: bool):
    url = f"sqlite+aiosqlite:///{tmp_path / 'b5.db'}"

    async def prepare() -> None:
        st = Store.connect(url)
        await st.create_all()
        await st.close()

    import asyncio

    asyncio.run(prepare())
    s = Settings(database_url=url, method="classical", forecaster="cv", suggestion_interval_s=0, test_hooks=hooks)
    return create_app(s, mqtt=False)


def plan_flight(c: TestClient) -> str:
    """A planned flight on the committed network (two route options), made the real way. Returns its flight id."""
    svc = app_state(c).service
    svc.clock = Clock()  # the telemetry below is stamped T0
    net = svc.planner.network
    origin, dest = "ev-sef", "ev-parramore"
    lat, lon = net.nodes[origin]["lat"], net.nodes[origin]["lon"]

    async def go() -> str:
        await svc.store.register_device(DEV, "passenger", callsign="N999AL")
        await svc.handle(str(Topic("aircraft", DEV, "telemetry")), telemetry(DEV, lat, lon, T0))
        out = await svc.handle(str(Topic("aircraft", DEV, "route-request")), route_request(DEV, dest))
        resp = RouteResponse.model_validate_json(out[0][1])
        assert resp.status == "ok" and len(resp.routes) == 2, resp.reason
        await svc.handle(
            str(Topic("aircraft", DEV, "route-selection")),
            selection(DEV, str(resp.request_id), str(resp.routes[0].route_id)),
        )
        return svc.flights[DEV]["flight_id"]

    return portal_of(c).call(go)


def test_the_path_does_not_exist_when_the_hooks_are_off(tmp_path: Path):
    with TestClient(make(tmp_path, hooks=False)) as c:
        operator_login(c)
        fid = plan_flight(c)
        assert c.post(PATH.format(fid)).status_code == 404
        assert not any("/api/ops/test/" in p for p in c.get("/openapi.json").json()["paths"])


def test_env_switch_turns_the_hooks_on_and_the_default_is_off(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("AEROLINK_TEST_HOOKS", raising=False)
    assert Settings.from_env().test_hooks is False
    monkeypatch.setenv("AEROLINK_TEST_HOOKS", "1")
    assert Settings.from_env().test_hooks is True
    monkeypatch.setenv("AEROLINK_TEST_HOOKS", "true")  # only the exact value 1 counts
    assert Settings.from_env().test_hooks is False


def test_an_operator_login_is_required(tmp_path: Path):
    with TestClient(make(tmp_path, hooks=True)) as c:
        assert c.post(PATH.format("x")).status_code == 401


def test_a_proposal_is_made_and_looks_like_any_other_reroute(tmp_path: Path):
    with TestClient(make(tmp_path, hooks=True)) as c:
        operator_login(c)
        fid = plan_flight(c)
        r = c.post(PATH.format(fid))
        assert r.status_code == 200, r.text
        row = r.json()
        assert row["trigger"] == "test" and row["status"] == "proposed" and row["flight_id"] == fid
        assert row["source"] == "aircraft" and row["simulated"] is False
        assert "requirement_change" in row and row["current"]["atc"]["requirement"] is not None
        assert row["proposed"]["route_id"] != row["current"]["route_id"]
        assert row["events"][0]["trigger"] == "test"
        assert [x["id"] for x in c.get("/api/ops/reroutes").json()["reroutes"]] == [row["id"]]  # REST list
        with c.websocket_connect("/ws/ops") as ws:  # the WebSocket state carries the same object
            state = ws.receive_json()
        assert state["payload"]["reroutes"][0]["id"] == row["id"]
        assert state["payload"]["reroutes"][0] == row
        assert c.post(PATH.format(fid)).status_code == 409  # one open proposal per flight
        # ATC approves it like any other: the pilot's pending_reroute shows the same trigger
        assert c.post(f"/api/ops/reroutes/{row['id']}/approve").json()["trigger"] == "test"


def test_unknown_flight_is_404_and_no_alternative_is_409(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    with TestClient(make(tmp_path, hooks=True)) as c:
        operator_login(c)
        fid = plan_flight(c)
        assert c.post(PATH.format("no-such-flight")).status_code == 404
        monkeypatch.setattr(app_state(c).service.planner, "alternatives", lambda **kw: None)
        r = c.post(PATH.format(fid))
        assert r.status_code == 409 and r.json()["detail"]["error"] == "no_alternative"
        assert c.get("/api/ops/reroutes").json() == {"reroutes": []}  # nothing was invented


@aio
async def test_same_shape_as_a_natural_proposal_and_the_requirement_change_is_filled(
    tmp_path: Path, fl_network: Network, monkeypatch: pytest.MonkeyPatch
):
    s = await build(tmp_path, fl_network)
    natural = await propose(s)
    await reroute.dismiss(s.svc, natural["id"], "op")
    flight_path = list(s.flight["path"])

    def fake(path: list[str], legs: Any) -> dict[str, Any]:
        return {"requirement": "none" if list(path) == flight_path else "clearance", "airspaces": [], "legs": []}

    monkeypatch.setattr(reroute, "requirement_for_path", fake)
    row = await reroute.propose_for_test(s.svc, s.flight["flight_id"])
    assert set(row) == set(natural)  # every contract field is there, filled the normal way
    assert row["trigger"] == "test" and natural["trigger"] == "faster"
    assert row["requirement_change"] == {"from": "none", "to": "clearance"}
    assert row["reason"] and row["gain_s"] == pytest.approx(row["current"]["eta_s"] - row["proposed"]["eta_s"], abs=5)
    stored = await s.svc.store.get_reroute(row["id"])
    assert stored is not None and stored["trigger"] == "test" and stored["events"][0]["trigger"] == "test"
    await reroute.approve(s.svc, row["id"], "op")  # later events of the record carry it too
    stored = await s.svc.store.get_reroute(row["id"])
    assert stored is not None and [e.get("trigger") for e in stored["events"]] == ["test", "test"]
