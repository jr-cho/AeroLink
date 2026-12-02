"""HTTP API (PLAN-Simplify §4.2), served behind Caddy at ``/api``. Request and response bodies of the contract
messages are the v5 models in ``aerolink.contracts``; the others are described on their endpoint.

Guards: **open** (no login), **ops** (Ops cookie), **pilot** (a screen paired to that aircraft), **ops|pilot** (either),
**device** (``Authorization: Bearer <device token>`` of a unit, or the simulator ingest token). No credentials is 401
``session_required``; a credential of the wrong kind, or for another aircraft, is 403 ``forbidden``. Errors are
``{"detail": {"error": <code>, "message": <text>}}``.

``/healthz`` and ``/readyz`` are in ``app.py``; login is in ``auth.py``, pairing in ``pilot.py``, the sockets in
``live_ws.py``.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import math
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from aerolink import contracts as c
from aerolink.service import devices
from aerolink.service.auth import err, ops_session
from aerolink.service.disclaimer import disclaimer, record_ack
from aerolink.service.pilot import (
    Principal,
    require_ops_only,
    require_ops_or_pilot,
    require_pilot,
    require_pilot_of,
    rt_of,
)
from aerolink.service.planner import ts
from aerolink.service.runtime import Runtime
from aerolink.sim.demo_flight import DemoFlightError, DemoFlightUnavailable

router = APIRouter()
log = logging.getLogger("aerolink.api")

TELEMETRY_MAX_AGE = timedelta(minutes=5)  # a record older than this is rejected
TELEMETRY_MAX_AHEAD = timedelta(seconds=30)  # a record stamped further ahead than this is rejected


def dump(model: BaseModel) -> dict[str, Any]:
    return model.model_dump(mode="json", by_alias=True)


# --- open ---------------------------------------------------------------------------------------------------------
@router.get("/api/disclaimer")
async def get_disclaimer() -> dict[str, str]:
    """The advisory texts both views show, with their version and the one-line banner."""
    return disclaimer()


class AckBody(BaseModel):
    model_config = ConfigDict(extra="ignore")
    version: str = Field(min_length=1, max_length=32)


@router.post("/api/auth/ack", status_code=204)
async def ops_ack(request: Request, body: AckBody, p: Principal = Depends(require_ops_only)) -> Response:
    """The Ops user accepts the one-time AI disclaimer for this login session (``GET /api/auth/me`` shows it)."""
    s = ops_session(request)
    assert s is not None and p.ops
    s.disclaimer_ack_version = body.version
    record_ack(body.version, by=p.ops)
    return Response(status_code=204)


# --- network ------------------------------------------------------------------------------------------------------
def network_geojson(rt: Runtime) -> dict[str, Any]:
    """The committed corridor network as GeoJSON; every site is marked ``destination: true|false``."""
    cached = rt.network_json
    if cached is None:
        data = json.loads(rt.settings.network_file.read_text())
        dests = set(rt.planner.network.destinations())
        for f in data["features"]:
            if f["properties"].get("kind") == "node" and "waypoint" not in f["properties"].get("types", []):
                f["properties"]["destination"] = f["properties"]["id"] in dests
        cached = rt.network_json = data
    return cached


@router.get("/api/network")
async def network(request: Request, _p: Principal = Depends(require_ops_or_pilot)) -> dict[str, Any]:
    return network_geojson(rt_of(request))


# --- telemetry in -----------------------------------------------------------------------------------------------------
def sim_token(secret: str) -> str:
    """The bearer token of ``sim.post`` (the hardware stand-in): derived from PAIRING_SECRET, never stored."""
    return hmac.new(secret.encode(), b"aerolink-sim-ingest", hashlib.sha256).hexdigest() if secret else ""


@router.post("/api/telemetry", status_code=202)
async def post_telemetry(request: Request) -> dict[str, Any]:
    """One telemetry v5 record or a batch of 1 to 100, from a unit: ``Authorization: Bearer <device token>``.

    The records' ``aircraft_id`` must all be the token's aircraft (403). A batch is accepted or rejected as a whole
    (422 with the validation errors). The simulator stand-in ``sim.post`` uses the simulator ingest token and may
    post any aircraft except a registered ``unit``. Answer: 202 ``{accepted, dropped: {reason: count}}``.
    """
    rt = rt_of(request)
    auth = request.headers.get("authorization", "")
    token = auth[7:].strip() if auth[:7].lower() == "bearer " else ""
    if not token:
        raise err(401, "token_required", "send Authorization: Bearer <device token>")
    unit = await rt.store.aircraft_for_token(devices.token_digest(token))
    sim_ok = bool(rt.settings.pairing_secret) and hmac.compare_digest(token, sim_token(rt.settings.pairing_secret))
    if unit is None and not sim_ok:
        raise err(401, "invalid_token", "unknown device token")
    try:
        payload = c.TelemetryPayload.model_validate_json(await request.body())
    except ValidationError as e:
        raise HTTPException(
            422, {"error": "invalid_telemetry", "message": "telemetry failed validation", "errors": _errors(e)}
        ) from e
    records = payload.records
    problems = telemetry_problems(rt, records, datetime.now(UTC))
    if problems:
        raise HTTPException(422, {"error": "invalid_telemetry", "message": problems[0]["message"], "errors": problems})
    for rec in records:
        if unit is not None and rec.aircraft_id != unit:
            raise err(403, "wrong_aircraft", f"this token is for {unit}, not {rec.aircraft_id}")
        if unit is None and rt.kind_of(rec.aircraft_id) == "unit":
            raise err(403, "wrong_aircraft", f"{rec.aircraft_id} is a unit: it needs its own device token")
    return rt.ingest(records)


def _errors(e: ValidationError) -> list[dict[str, Any]]:
    return [{"loc": [str(x) for x in d["loc"]], "message": d["msg"]} for d in e.errors()][:20]


def network_bbox(rt: Runtime) -> tuple[float, float, float, float]:
    """``(min_lat, min_lon, max_lat, max_lon)`` of the network (nodes and corridor geometry) plus the margin."""
    if rt.bbox is None:
        net = rt.planner.network
        lats = [p["lat"] for p in net.nodes.values() if "lat" in p]
        lons = [p["lon"] for p in net.nodes.values() if "lon" in p]
        for e in net.edges.values():
            lons += [g[0] for g in e.geometry]
            lats += [g[1] for g in e.geometry]
        lo_lat, hi_lat, lo_lon, hi_lon = min(lats), max(lats), min(lons), max(lons)
        dlat = rt.settings.bbox_margin_m / 111_320.0
        dlon = rt.settings.bbox_margin_m / (111_320.0 * math.cos(math.radians((lo_lat + hi_lat) / 2)))
        rt.bbox = (lo_lat - dlat, lo_lon - dlon, hi_lat + dlat, hi_lon + dlon)
    return rt.bbox


def telemetry_problems(rt: Runtime, records: list[c.Telemetry], now: datetime) -> list[dict[str, Any]]:
    """The reasons a batch is refused beyond the contract's own ranges (speed 0 to 150 m/s, heading 0 to <360 deg):
    a position outside the network's area, a timestamp older than 5 min or more than 30 s ahead."""
    lo_lat, lo_lon, hi_lat, hi_lon = network_bbox(rt)
    out: list[dict[str, Any]] = []
    for i, r in enumerate(records):
        if not (lo_lat <= r.lat <= hi_lat and lo_lon <= r.lon <= hi_lon):
            out.append({"loc": [str(i), "lat/lon"], "message": "position is outside the corridor network's area"})
        if r.timestamp < now - TELEMETRY_MAX_AGE:
            out.append({"loc": [str(i), "timestamp"], "message": "timestamp is more than 5 minutes old"})
        elif r.timestamp > now + TELEMETRY_MAX_AHEAD:
            out.append({"loc": [str(i), "timestamp"], "message": "timestamp is more than 30 seconds ahead"})
    return out[:20]


# --- routes and flights
def _origin_of(rt: Runtime, aircraft_id: str) -> str | None:
    track = rt.live.tracks.get(aircraft_id)
    if rt.sim is not None and rt.sim.position_node(aircraft_id) and (track is None or track.grounded):
        return rt.sim.position_node(aircraft_id)
    return rt.planner.snap(track.last.lat, track.last.lon) if track else None


@router.post("/api/routes")
async def post_routes(request: Request, p: Principal = Depends(require_ops_or_pilot)) -> dict[str, Any]:
    """Route request v5 -> route response v5: ranked options, the shortest path marked, ``T``, ``P``, ``lambda``, ``C``,
    ETA, congestion per segment at the time the aircraft reaches it, and a template explanation. The origin is the
    aircraft's own position. A pilot may only ask for its own aircraft; a destination that is not a site an aircraft
    can fly to is a 422."""
    rt = rt_of(request)
    try:
        body = c.RouteRequest.model_validate_json(await request.body())
    except ValidationError as e:
        raise HTTPException(
            422, {"error": "invalid_request", "message": "bad route request", "errors": _errors(e)}
        ) from e
    if p.pilot and not p.ops:
        require_pilot_of(p, body.aircraft_id)
    if body.aircraft_id not in rt.aircraft and body.aircraft_id not in rt.live.tracks:
        raise err(404, "unknown_aircraft", f"{body.aircraft_id} is not a known aircraft")
    if body.destination_node not in rt.planner.network.destinations():
        if body.destination_node not in rt.planner.network.nodes:
            raise err(422, "unknown_site", f"{body.destination_node} is not a site of the network")
        raise err(422, "not_a_destination", f"{body.destination_node} is not a site an aircraft can fly to")
    origin = _origin_of(rt, body.aircraft_id)
    if origin == body.destination_node:
        raise err(422, "same_origin_destination", f"{body.aircraft_id} is already at {body.destination_node}")
    resp = await asyncio.to_thread(
        rt.planner.plan_v5,
        request_id=body.request_id,
        aircraft_id=body.aircraft_id,
        origin=origin,
        destination=body.destination_node,
        now=datetime.now(UTC),
        planned=rt.plans(),
        traffic_horizon_s=body.traffic_horizon_min * 60 if body.traffic_horizon_min is not None else None,
    )
    data = dump(resp)
    try:
        await rt.store.save_route_request(str(body.request_id), body.aircraft_id, origin, body.destination_node, data)
    except Exception:  # noqa: BLE001 - a repeated request id: serve the stored answer, never recompute
        stored = await rt.store.get_route_request(str(body.request_id))
        if stored is not None and stored["aircraft_id"] == body.aircraft_id:
            return stored["response"]
        raise err(409, "request_id_conflict", "request_id already belongs to another request") from None
    return data


@router.post("/api/flights", status_code=201)
async def post_flight(request: Request, p: Principal = Depends(require_ops_or_pilot)) -> dict[str, Any]:
    """Route selection v5 (the option the pilot picked) -> the planned ``flight``. Pilot of that aircraft only. For an
    idle demo aircraft the simulator flies the route one-way plus a counterfactual on the other route (it answers
    within about 2 s); the flight is then ``flying`` and gets its ``result`` when it lands."""
    rt = rt_of(request)
    try:
        sel = c.RouteSelection.model_validate_json(await request.body())
    except ValidationError as e:
        raise HTTPException(
            422, {"error": "invalid_request", "message": "bad route selection", "errors": _errors(e)}
        ) from e
    require_pilot_of(p, sel.aircraft_id)
    stored = await rt.store.get_route_request(str(sel.request_id))
    if stored is None or stored["aircraft_id"] != sel.aircraft_id:
        raise err(404, "unknown_route", "no such route request for this aircraft")
    options = [c.RouteOption.model_validate(o, strict=False) for o in stored["response"].get("options", [])]
    option = next((o for o in options if o.option_id == sel.option_id), None)
    if option is None:
        raise err(404, "unknown_route", "that option was not offered for this request")
    existing = rt.active_flight_of(sel.aircraft_id)
    if existing is not None:
        if existing["option"]["option_id"] == str(option.option_id):
            return dump(rt.flight_body(existing))
        if existing["status"] == "flying":
            raise err(409, "already_flying", "end the current flight first")
        await rt.set_flight(existing["flight_id"], status="ended")  # a planned flight is replaced
    kind = rt.kind_of(sel.aircraft_id)
    if kind == "demo":
        sim = rt.sim
        if sim is None or not sim.can_fly(sel.aircraft_id):
            raise err(409, "sim_unavailable", "the simulator is not running or this aircraft is busy")
        alts = _alternatives(options, option)
        try:
            row = await sim.start_demo_flight(sel.aircraft_id, option, alts, str(sel.request_id))
        except DemoFlightError as e:
            raise err(422, "route_not_flyable", str(e)) from e
        except DemoFlightUnavailable as e:
            raise err(503, "demo_flight_unavailable", "the flight simulation failed or took too long: try again") from e
        except RuntimeError as e:
            raise err(409, "sim_unavailable", str(e)) from e
    else:
        row = await rt.add_flight(
            aircraft_id=sel.aircraft_id,
            source="pilot",
            request_id=str(sel.request_id),
            option=option,
            departure_s=datetime.now(UTC).timestamp(),
            status="planned",
        )
    return dump(rt.flight_body(row))


def _alternatives(options: list[c.RouteOption], chosen: c.RouteOption) -> list[tuple[str, c.RouteOption]]:
    """The options to simulate against the chosen one, best candidate first, with the role each would play.

    Chosen is the recommended and not the shortest: the shortest path (role ``shortest``). Chosen is the shortest and
    not the recommended: the recommended option (``recommended``). Chosen is both: the best other options in ranked
    order (``next_best``); the first that can be flown is used.
    """
    others = [o for o in options if o.option_id != chosen.option_id and o.path != chosen.path]
    if chosen.is_recommended and not chosen.is_shortest:
        return [("shortest", o) for o in others if o.is_shortest][:1]
    if chosen.is_shortest and not chosen.is_recommended:
        return [("recommended", o) for o in others if o.is_recommended][:1]
    return [("next_best", o) for o in others]


async def _flight_for(rt: Runtime, flight_id: str) -> dict[str, Any]:
    try:
        UUID(flight_id)
    except ValueError:
        raise err(404, "unknown_flight", "no such flight") from None
    row = rt.flights.get(flight_id) or await rt.store.get_flight(flight_id)
    if row is None:
        raise err(404, "unknown_flight", "no such flight")
    return row


@router.post("/api/flights/{flight_id}/end")
async def end_flight(flight_id: str, request: Request, p: Principal = Depends(require_pilot)) -> dict[str, Any]:
    """End the flight (pilot of its aircraft only). A demo aircraft that has not landed goes back to idle on its origin
    pad and no result is recorded."""
    rt = rt_of(request)
    row = await _flight_for(rt, flight_id)
    require_pilot_of(p, row["aircraft_id"])
    if row["status"] in ("planned", "flying"):
        if rt.sim is not None and rt.kind_of(row["aircraft_id"]) == "demo":
            await rt.sim.end_demo_flight(flight_id)
        else:
            await rt.set_flight(flight_id, status="ended")
    return dump(rt.flight_body(rt.flights.get(flight_id) or await _flight_for(rt, flight_id)))


@router.get("/api/flights/{flight_id}")
async def get_flight(flight_id: str, request: Request, p: Principal = Depends(require_ops_or_pilot)) -> dict[str, Any]:
    rt = rt_of(request)
    row = await _flight_for(rt, flight_id)
    if not p.ops:
        require_pilot_of(p, row["aircraft_id"])
    return dump(rt.flight_body(row))


# --- state and traffic
@router.get("/api/state")
async def state(request: Request, _p: Principal = Depends(require_ops_or_pilot)) -> dict[str, Any]:
    """Aircraft (live) and active flights, the simulator state and the traffic-state estimate (aircraft per node
    with their mean speed, parked aircraft per site against its pads)."""
    rt = rt_of(request)
    snap = rt.live_snapshot()
    return {
        "server_time": snap.server_time.isoformat(),
        "forecaster": snap.forecaster,
        "degraded": snap.degraded,
        "sim": dump(snap.sim),
        "aircraft": [dump(a) for a in snap.aircraft],
        "flights": [dump(f) for f in snap.flights],
        "estimate": rt.estimate(),
    }


@router.get("/api/traffic")
async def traffic(request: Request, _p: Principal = Depends(require_ops_or_pilot)) -> dict[str, Any]:
    """Current and predicted traffic level per corridor edge (now, in 15 min, in 30 min), as of the last forecast."""
    return dump(rt_of(request).traffic_now())


# --- aircraft registry (Ops)
@router.get("/api/aircraft")
async def list_aircraft(request: Request, _p: Principal = Depends(require_ops_only)) -> list[dict[str, Any]]:
    """Pairable aircraft: id, callsign, kind (demo|unit), status (idle|paired|flying), paired screens, last fix and
    ``pairing_url`` (the URL inside the QR; null when the code exists only as a hash: a unit, or a rotated code)."""
    rt = rt_of(request)
    out = []
    for aid, row in sorted(rt.aircraft.items()):
        track = rt.live.tracks.get(aid)
        code = await _pairing_code(rt, await rt.store.get_aircraft(aid, secrets=True) or row)
        out.append(
            {
                "id": aid,
                "callsign": row["callsign"],
                "kind": row["kind"],
                "status": rt.status_of(aid, track),
                "paired_screens": rt.screens.get(aid, 0),
                "last_seen": track.last.timestamp.isoformat() if track else None,
                "last_telemetry": dump(_telemetry_of(track)) if track else None,
                "pairing_url": devices.pairing_url(_site(rt), aid, code) if code and _site(rt) else None,
            }
        )
    return out


def _telemetry_of(track) -> c.Telemetry:
    return track.last


def _site(rt: Runtime) -> str:
    return rt.settings.aerolink_site


async def _pairing_code(rt: Runtime, row: dict[str, Any]) -> str | None:
    """The code behind a QR: a demo aircraft's derived code (always); a unit's exists only as a hash."""
    if row["kind"] == "demo" and rt.settings.pairing_secret:
        return devices.demo_code(rt.settings.pairing_secret, row["id"], row.get("code_epoch") or 0)
    return None


@router.get("/api/aircraft/{aircraft_id}/qr")
async def aircraft_qr(aircraft_id: str, request: Request, _p: Principal = Depends(require_ops_only)) -> Response:
    """SVG QR code of ``{AEROLINK_SITE}/device/{id}?code={code}``. It contains the code: Ops only, never cached.
    409 ``code_not_recoverable`` for a unit (its code exists only as a hash): rotate it."""
    rt = rt_of(request)
    row = await rt.store.get_aircraft(aircraft_id, secrets=True)
    if row is None:
        raise err(404, "unknown_aircraft", f"{aircraft_id} is not registered")
    code = await _pairing_code(rt, row)
    if code is None:
        raise err(
            409, "code_not_recoverable", "this aircraft's code is stored as a hash; rotate it to get a new QR code"
        )
    if not _site(rt):
        raise err(409, "site_not_configured", "set AEROLINK_SITE: it goes into the QR code")
    svg = devices.qr_svg(devices.pairing_url(_site(rt), aircraft_id, code))
    return Response(svg, media_type="image/svg+xml", headers={"Cache-Control": "no-store"})


@router.post("/api/aircraft/{aircraft_id}/rotate-code")
async def rotate_code(aircraft_id: str, request: Request, _p: Principal = Depends(require_ops_only)) -> Response:
    """New pairing code (a demo aircraft's next derived code, a unit's new random one stored as a hash); every screen of
    the aircraft is signed out. The code and its QR are in the answer once: ``{aircraft_id, code, url, qr_svg}``."""
    rt = rt_of(request)
    if await rt.store.get_aircraft(aircraft_id) is None:
        raise err(404, "unknown_aircraft", f"{aircraft_id} is not registered")
    row = await rt.store.get_aircraft(aircraft_id)
    assert row is not None
    if row["kind"] == "demo":  # the next code in the derived sequence: always showable again
        epoch = await rt.store.rotate_demo_code(aircraft_id)
        assert epoch is not None
        code: str | None = devices.demo_code(rt.settings.pairing_secret, aircraft_id, epoch)
    else:
        code = await devices.set_new_code(rt.store, aircraft_id)
    assert code is not None
    await rt.refresh_registry()
    rt.changed.set()
    url = devices.pairing_url(_site(rt) or "https://localhost", aircraft_id, code)
    return JSONResponse(
        {"aircraft_id": aircraft_id, "code": code, "url": url, "qr_svg": devices.qr_svg(url)},
        headers={"Cache-Control": "no-store"},
    )


# --- scenarios (Ops)
def scenario_description(rt: Runtime, name: str) -> str:
    """The first comment line of the scenario file (they open with a one-line description)."""
    try:
        for line in (rt.settings.scenarios_dir / f"{name}.yaml").read_text().splitlines():
            if line.startswith("#") and line.strip("# ").strip():
                return line.strip("# ").strip()
    except OSError:
        pass
    return ""


@router.get("/api/scenarios")
async def scenarios(request: Request, _p: Principal = Depends(require_ops_only)) -> dict[str, Any]:
    """``{current, state, scenarios: [{name, description}]}``."""
    rt = rt_of(request)
    names = sorted(p.stem for p in rt.settings.scenarios_dir.glob("*.yaml"))
    return {
        "current": rt.sim.scenario_name if rt.sim else None,
        "state": rt.sim.state if rt.sim else "disabled",
        "scenarios": [{"name": n, "description": scenario_description(rt, n)} for n in names],
    }


class ScenarioBody(BaseModel):
    model_config = ConfigDict(extra="ignore")
    name: str | None = None
    scenario: str | None = None  # accepted as an alias of ``name``


@router.put("/api/scenario")
async def put_scenario(
    request: Request, body: ScenarioBody, _p: Principal = Depends(require_ops_only)
) -> dict[str, Any]:
    """Switch to a scenario, or restart the current one. Every scripted aircraft leaves, every flight ends and every
    demo aircraft is back at its home pad, idle. 422 for an unknown scenario, 409 when the simulator is disabled."""
    rt = rt_of(request)
    if rt.sim is None:
        raise err(409, "sim_disabled", "the in-process simulator is disabled (SIM_ENABLED=0)")
    name = body.name or body.scenario
    if not name or name not in rt.sim.scenario_names():
        raise err(422, "unknown_scenario", f"{name!r} is not one of the scenarios")
    await rt.sim.switch(name)
    return {"scenario": name, "state": rt.sim.state}


# --- evaluation (Ops)
@router.get("/api/eval")
async def eval_results(request: Request, _p: Principal = Depends(require_ops_only)) -> dict[str, Any]:
    """Offline evaluation: ``eval-results/eval.json`` exactly as the eval harness wrote it."""
    path = rt_of(request).settings.eval_dir / "eval.json"
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        raise err(404, "eval_not_available", "no evaluation results are available") from None
    return data if isinstance(data, dict) else {}


@router.get("/api/predictions/accuracy")
async def prediction_accuracy(request: Request, _p: Principal = Depends(require_ops_only)) -> dict[str, Any]:
    """Live predictions against what happened, over the recent landed flights: ``{forecaster, n_flights, eta_mae_s,
    eta_p90_abs_error_s, coverage, samples: [{flight_id, callsign, predicted_arrival, actual_arrival, error_s}]}``.
    ``error_s`` = actual - predicted (positive: later than predicted); ``coverage`` is the share of flights that landed
    inside the predicted p10 to p90 window. With ``SIM_SPEED`` above 1 flights land sooner than predicted."""
    rt = rt_of(request)
    samples, errors, inside = [], [], 0
    for f in await rt.store.list_flights(limit=500):
        if f["status"] == "landed" and f.get("landed_at_s"):
            err_s = f["landed_at_s"] - f["predicted_eta_s"]
            eta = f["option"]["eta"]
            lo = datetime.fromisoformat(eta["p10"].replace("Z", "+00:00")).timestamp()
            hi = datetime.fromisoformat(eta["p90"].replace("Z", "+00:00")).timestamp()
            inside += lo <= f["landed_at_s"] <= hi
            errors.append(abs(err_s))
            samples.append(
                {
                    "flight_id": f["flight_id"],
                    "callsign": rt.callsign_of(f["aircraft_id"]),
                    "predicted_arrival": ts(f["predicted_eta_s"]).isoformat(),
                    "actual_arrival": ts(f["landed_at_s"]).isoformat(),
                    "error_s": round(err_s, 1),
                }
            )
    errors.sort()
    return {
        "forecaster": rt.planner.forecaster.name,
        "n_flights": len(samples),
        "eta_mae_s": round(sum(errors) / len(errors), 1) if errors else None,
        "eta_p90_abs_error_s": round(errors[min(len(errors) - 1, int(0.9 * len(errors)))], 1) if errors else None,
        "coverage": round(inside / len(samples), 3) if samples else None,
        "samples": samples[:200],
    }
