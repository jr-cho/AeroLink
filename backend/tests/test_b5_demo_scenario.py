"""B5 part 1: ``scenarios/demo_congestion.yaml`` makes the existing reroute engine propose within 4 simulated minutes.

The scenario is run offline by the simulator; its telemetry and departures are then fed to a real ``Service`` on a
manual clock (the service clock, no waiting), and the service's own ``suggest`` and ``reroute_scan`` loops are called
at their configured intervals. Nothing in the engine is changed: the data alone builds the congestion.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

from conftest import NETWORK_FILE
from test_u1_reroute import aio

from aerolink.network import Network
from aerolink.service.clearance import load_legs
from aerolink.service.core import Service
from aerolink.service.planner import Planner
from aerolink.service.settings import Settings
from aerolink.service.store import Store
from aerolink.sim.live import Action, build_schedule, option_path, stamp
from aerolink.sim.runner import run_simulation
from aerolink.sim.scenarios import load_scenario

SCENARIO = Path(__file__).resolve().parents[1] / "scenarios" / "demo_congestion.yaml"
START = datetime(2026, 11, 28, 12, 0, tzinfo=UTC)
WINDOW_S = 240.0  # about 4 simulated minutes (measured: first proposal at 210 s classical, 250 s aerolink)
SETTINGS = Settings()  # the intervals the real stack uses (suggestion 120 s, reroute scan 10 s)


async def depart(svc: Service, a: Action, now: datetime) -> None:
    """What the live simulator does at a departure: route-request, then select the option that is the flown path."""
    rid = str(uuid4())
    req = {
        "schema_version": "4.0", "message_id": str(uuid4()), "request_id": rid, "aircraft_id": a.aircraft_id,
        "vehicle_type": a.vehicle_type, "timestamp": now.isoformat(), "destination_node": a.path[-1],
    }  # fmt: skip
    out = await svc.handle(f"aerolink/sim/{a.aircraft_id}/route-request", json.dumps(req).encode())
    resp = json.loads(out[0][1]) if out else {}
    route = next((r for r in resp.get("routes", []) if option_path(a.path[0], r) == list(a.path)), None)
    assert route is not None, f"{a.aircraft_id}: the flown path is not one of the offered options"
    sel = {
        "schema_version": "4.0", "message_id": str(uuid4()), "request_id": rid, "aircraft_id": a.aircraft_id,
        "route_id": route["route_id"], "timestamp": now.isoformat(),
    }  # fmt: skip
    await svc.handle(f"aerolink/sim/{a.aircraft_id}/route-selection", json.dumps(sel).encode())


@aio
async def test_the_scenario_loads_and_says_it_is_synthetic():
    sc = load_scenario(SCENARIO)
    assert sc.name == "demo_congestion" and sc.schedule and sc.duration_s == 3600
    assert "SYNTHETIC" in SCENARIO.read_text().splitlines()[0]


@aio
async def test_a_different_route_is_proposed_within_four_simulated_minutes(tmp_path: Path):
    net = Network.from_geojson(NETWORK_FILE)
    result = run_simulation(net, load_scenario(SCENARIO), None, None, True)
    now = [START]
    store = Store.connect(f"sqlite+aiosqlite:///{tmp_path / 'demo.db'}")
    await store.create_all()
    svc = Service(store, Planner(net, Settings(method="classical", forecaster="cv")), clock=lambda: now[0])
    await svc.start()
    svc.atc_legs = load_legs(NETWORK_FILE)
    scan_s, suggest_s = SETTINGS.reroute_interval_s, SETTINGS.suggestion_interval_s
    next_scan, next_suggest = scan_s, suggest_s

    async def advance(to_s: float) -> None:
        nonlocal next_scan, next_suggest
        while next_scan <= to_s:
            now[0] = START + timedelta(seconds=next_scan)
            await svc.reroute_scan()
            next_scan += scan_s
        while next_suggest <= to_s:
            now[0] = START + timedelta(seconds=next_suggest)
            await svc.suggest()
            next_suggest += suggest_s

    departures = 0
    for a in build_schedule(result):
        if a.offset_s > WINDOW_S:
            break
        await advance(a.offset_s)
        now[0] = START + timedelta(seconds=a.offset_s)
        if a.kind in ("telemetry", "ground") and a.record is not None:
            await svc.handle(f"aerolink/sim/{a.aircraft_id}/telemetry", json.dumps(stamp(a.record, now[0])).encode())
        elif a.kind == "depart":
            departures += 1
            await depart(svc, a, now[0])
    await advance(WINDOW_S)

    rows = await store.reroutes_where(None)
    assert departures >= 8, "the scenario must put enough flights in the air in the first minutes"
    assert rows, "the engine proposed nothing in 4 simulated minutes"
    first = min(r["created_at"] for r in rows)
    assert first.replace(tzinfo=UTC) <= START + timedelta(seconds=WINDOW_S)
    assert all(r["trigger"] in ("faster", "conflict", "medical") for r in rows)  # natural proposals, none from the hook
    for r in rows:  # a real reroute: not the stretch the flight already has ahead of it
        cur, new = r["current"]["path"], r["proposed"]["path"]
        assert new != (cur[cur.index(new[0]) :] if new[0] in cur else cur), r["proposed"]["path"]
        assert r["gain_s"] >= 0
