"""In-flight reroute: while a pilot flies, offer a faster path to the same destination, and take the pilot's answer.

AeroLink is advisory: it suggests, the pilot decides. Every ``CHECK_S`` the advisor scores the current route and the
alternatives that leave it at a node still ahead of the aircraft, each as the AI's leg times *plus* the corridor speeds
other aircraft are flying right now (the larger of the two per leg). A route that is clearly faster is offered
(``contracts.RerouteOffer``, carried in the pilot snapshot); ``POST /api/flights/{flight_id}/reroute`` accepts or
declines it.
"""

from __future__ import annotations

import asyncio
import functools
import logging
import time
from dataclasses import dataclass
from typing import Any
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import ValidationError

from aerolink import contracts as c
from aerolink.network import Network
from aerolink.service.api import _errors, _flight_for, dump
from aerolink.service.auth import err
from aerolink.service.pilot import Principal, require_pilot, require_pilot_of, rt_of
from aerolink.service.planner import Planner, option_eta_by_node
from aerolink.service.runtime import Runtime
from aerolink.sim.demo_flight import DemoFlightError, DemoFlightUnavailable, SwitchPointPassed

log = logging.getLogger("aerolink.reroute")
router = APIRouter()

CHECK_S = 5.0  # wall seconds between checks
MIN_SAVING_S = 120.0  # an offer must save at least this much ...
MIN_FRACTION = 0.10  # ... and at least this share of the time left on the current route
SLOW_RATIO = 0.8  # an observed corridor slower than this share of normal speed is "slow" in the reason text
K_SUFFIXES = 3


# --- the pure parts -----------------------------------------------------------------------------------------------
def worth_offering(current_s: float, offered_s: float) -> bool:
    """The offer rule: saves at least ``MIN_SAVING_S`` and at least ``MIN_FRACTION`` of the time left now."""
    saving = current_s - offered_s
    return saving >= MIN_SAVING_S and saving >= MIN_FRACTION * current_s


@functools.lru_cache(maxsize=1024)
def _suffixes(network: Network, node: str, destination: str) -> tuple[tuple[str, ...], ...]:
    return tuple(tuple(p) for p in network.shortest_paths(node, destination, k=K_SUFFIXES))


def candidates(
    network: Network, path: list[str], next_index: int, blocked: set[tuple[str, ...]]
) -> list[tuple[list[str], str]]:
    """Whole alternative routes that leave ``path`` at a node ahead of the aircraft, each with its switch node (the
    last node it shares with ``path``). None repeats a node, or was declined or cannot be flown."""
    dest = path[-1]
    seen: set[tuple[str, ...]] = {tuple(path)}
    out: list[tuple[list[str], str]] = []
    for j in range(next_index, len(path) - 1):
        for suffix in _suffixes(network, path[j], dest):
            q = (*path[:j], *suffix)
            if q in seen or len(set(q)) != len(q) or q in blocked:
                continue
            seen.add(q)
            common = 0
            while common < len(path) and common < len(q) and path[common] == q[common]:
                common += 1
            out.append((list(q), q[common - 1]))
    return out


def reason_for(planner: Planner, path: list[str], next_index: int, extras: dict[str, Any]) -> str:
    """The slowest observed corridor ahead on the current route, in words (minutes and percentages only)."""
    observed = extras.get("observed")
    worst: tuple[float, str, str] | None = None
    if observed is not None:
        for u, v in zip(path[next_index:], path[next_index + 1 :], strict=False):
            ratio = observed.edge_ratio.get(planner.network.edge_between(u, v).edge_id)
            if ratio is not None and ratio < SLOW_RATIO and (worst is None or ratio < worst[0]):
                worst = (ratio, u, v)
    if worst is None:
        return "Traffic predicted ahead on your current route."
    ratio, u, v = worst
    pct = round(ratio * 100)
    return (
        f"{planner.names.get(u, u)} to {planner.names.get(v, v)} ahead: aircraft are flying at {pct}% of normal speed."
    )


@dataclass(frozen=True)
class FlightView:
    """What one check needs of a flight, copied on the event loop so the worker thread reads nothing that changes."""

    flight_id: str
    path: list[str]
    position: tuple[float, float, float]  # lat, lon, ground speed
    blocked: frozenset[tuple[str, ...]]
    previous: c.RerouteOffer | None


def find_offer(
    planner: Planner, view: FlightView, now: float, planned: list, extras: dict[str, Any]
) -> c.RerouteOffer | None:
    """The offer for one flight right now, or None. Synchronous and free of side effects (run it in a thread)."""
    path = view.path
    lat, lon, _ = view.position
    nxt = planner.next_node(path, lat, lon)
    i_next = path.index(nxt)
    if nxt == path[-1]:
        return None
    options = candidates(planner.network, path, i_next, set(view.blocked))
    if not options:
        return None
    current = planner.remaining_s(path, i_next, now, view.position, planned, extras)
    best: tuple[float, list[str], str] | None = None
    for q, switch in options:
        if path.index(switch) < i_next:
            continue
        r = planner.remaining_s(q, i_next, now, view.position, planned, extras)
        if best is None or r < best[0]:
            best = (r, q, switch)
    if best is None or not worth_offering(current, best[0]):
        return None
    offered, q, switch = best
    prev = view.previous
    names = planner.names
    after = q[q.index(switch) + 1]
    return c.RerouteOffer(
        offer_id=prev.offer_id if prev is not None and prev.path == q else uuid4(),
        flight_id=UUID(view.flight_id),
        switch_node=switch,
        path=q,
        waypoints=planner._waypoints(q),
        current_remaining_s=current,
        offered_remaining_s=offered,
        saving_s=current - offered,
        reason=reason_for(planner, path, i_next, extras),
        explanation=(
            f"A faster route via {names.get(after, after)} is available: "
            f"about {round((current - offered) / 60)} min sooner."
        ),
    )


# --- the periodic check ----------------------------------------------------------------------------------------------
def eligible(rt: Runtime) -> list[dict[str, Any]]:
    return [
        r
        for r in rt.active_flights()
        if r["status"] == "flying" and r["source"] == "pilot" and r["aircraft_id"] in rt.live.tracks
    ]


async def check_flight(rt: Runtime, row: dict[str, Any], now: float, planned: list, extras: dict[str, Any]) -> None:
    fid, path = row["flight_id"], list(row["path"])
    track = rt.live.tracks[row["aircraft_id"]]
    view = FlightView(
        fid,
        path,
        (track.last.lat, track.last.lon, track.last.ground_speed_mps),
        frozenset(rt.reroute_blocked.get(fid, ())),
        rt.offers.get(fid),
    )
    offer = await asyncio.to_thread(find_offer, rt.planner, view, now, planned, extras)
    async with rt.reroute_lock(fid):  # a decision may have been taken meanwhile: then this answer is stale
        if row["status"] != "flying" or list(row["path"]) != path:
            return
        if offer is not None and tuple(offer.path) in rt.reroute_blocked.get(fid, ()):
            offer = None
        rt.set_offer(fid, offer)


async def check_all(rt: Runtime) -> None:
    """One pass over the flying pilot flights. One flight failing does not stop the others."""
    rows = eligible(rt)
    for fid in [f for f in rt.offers if f not in {r["flight_id"] for r in rows}]:
        rt.set_offer(fid, None)  # no longer flying (or no live track)
    if not rows:
        return
    now = time.time()
    extras = await asyncio.to_thread(rt.planner._engine_extras, now)  # one observation for every flight
    planned = rt.plans()
    for row in rows:
        try:
            await check_flight(rt, row, now, planned, extras)
        except Exception:
            log.exception("reroute check of flight %s failed", row["flight_id"])


# --- the decision endpoint -----------------------------------------------------------------------------------------
@router.post("/api/flights/{flight_id}/reroute")
async def decide(flight_id: str, request: Request, p: Principal = Depends(require_pilot)) -> dict[str, Any]:
    """The pilot's answer to the offer on this flight (pilot of its aircraft only). ``decline`` stops that route being
    offered again on this flight. ``accept`` switches the flight to the offered route (a demo aircraft's simulated
    flight leaves its path at the switch node)."""
    rt = rt_of(request)
    try:
        decision = c.RerouteDecision.model_validate_json(await request.body())
    except ValidationError as e:
        raise HTTPException(
            422, {"error": "invalid_request", "message": "bad reroute decision", "errors": _errors(e)}
        ) from e
    row = await _flight_for(rt, flight_id)
    require_pilot_of(p, row["aircraft_id"])
    async with rt.reroute_lock(flight_id):
        row = rt.flights.get(flight_id) or row
        if row["status"] != "flying":
            raise err(409, "not_flying", "this flight is not flying")
        offer = rt.offers.get(flight_id)
        if offer is None or offer.offer_id != decision.offer_id:
            raise err(409, "offer_expired", "that reroute is no longer on offer")
        if decision.decision == "decline":
            rt.reroute_blocked.setdefault(flight_id, set()).add(tuple(offer.path))
            rt.set_offer(flight_id, None)
        else:
            await _accept(rt, row, offer)
    return dump(rt.flight_body(rt.flights.get(flight_id) or row))


def _expire(rt: Runtime, flight_id: str, *, unflyable: tuple[str, ...] | None = None) -> None:
    if unflyable is not None:
        rt.reroute_blocked.setdefault(flight_id, set()).add(unflyable)
    rt.set_offer(flight_id, None)


async def _accept(rt: Runtime, row: dict[str, Any], offer: c.RerouteOffer) -> None:
    fid, planner = row["flight_id"], rt.planner
    path, q = list(row["path"]), list(offer.path)
    track = rt.live.tracks.get(row["aircraft_id"])
    if track is None:
        _expire(rt, fid)
        raise err(409, "offer_expired", "the aircraft position is not known any more")
    position = (track.last.lat, track.last.lon, track.last.ground_speed_mps)
    i_next = path.index(planner.next_node(path, position[0], position[1]))
    if offer.switch_node not in path or path.index(offer.switch_node) < i_next or q[:i_next] != path[:i_next]:
        _expire(rt, fid)
        raise err(409, "offer_expired", "the aircraft has passed the point where the new route starts")
    prev = c.RouteOption.model_validate(row["option"], strict=False)
    now = time.time()
    option = await asyncio.to_thread(planner.reroute_option, q, i_next, now, rt.plans(), prev, position)
    if rt.kind_of(row["aircraft_id"]) == "demo" and rt.sim is not None:
        try:
            await rt.sim.switch_demo_route(fid, option, offer.switch_node)
        except SwitchPointPassed as e:
            _expire(rt, fid)
            raise err(409, "offer_expired", "the aircraft has passed the point where the new route starts") from e
        except DemoFlightError as e:
            _expire(rt, fid, unflyable=tuple(q))
            raise err(422, "route_not_flyable", str(e)) from e
        except DemoFlightUnavailable as e:
            raise err(503, "demo_flight_unavailable", "the flight simulation failed or took too long: try again") from e
        except RuntimeError as e:
            _expire(rt, fid)
            raise err(409, "offer_expired", str(e)) from e
    rt.set_offer(fid, None)
    await rt.set_flight(
        fid,
        path=q,
        option=option.model_dump(mode="json"),
        eta_by_node=option_eta_by_node(option),
        predicted_eta_s=option.eta.time.timestamp(),
    )
