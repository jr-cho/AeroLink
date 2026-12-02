"""A pilot's flight for an idle demo aircraft, flown one-way through the real simulator (PLAN-Simplify D16, R10).

The scripted scenario is a deterministic replay and is **never re-simulated**: ``record_scripted`` runs it once with
``run_simulation`` and keeps a frame (the world after each step) per step. ``fly_demo`` then steps one extra aircraft
through the simulator's own rules (departure release, climb, cruise, separation following and conflict probing,
holding for a pad, landing) in a view built from those frames each step: the scripted aircraft and pads are copies of
the scripted world at that moment, so the scripted aircraft never see or react to the demo aircraft and their
telemetry stays byte-identical. The demo aircraft yields: it queues behind the scripted aircraft for a pad, follows
and gives way under the separation rules, and stops short of any scripted aircraft closer than the minimum separation.

Frames wrap around the end of the scenario (the live replay loops), so a flight can always finish.

Limits (see the EPIC-04 report): only scripted aircraft within ``VIEW_RADIUS_M`` of the demo aircraft take part in the
separation rules (a cost bound); the demo aircraft never books an arrival slot (it requests the pad on approach and
queues first come, first served); the scripted aircraft cannot see its pad slot, so a scripted arrival can land on a
pad the demo aircraft is leaving.
"""

from __future__ import annotations

import asyncio
import copy
import math
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta

import numpy as np

from aerolink.network import Network
from aerolink.sim import pads as padlib
from aerolink.sim.clock import SimClock
from aerolink.sim.controller import ControllerConfig, ShortestPathAdvisor
from aerolink.sim.fleet import pad_position
from aerolink.sim.pilot import Pilot
from aerolink.sim.runner import SimulationResult, run_simulation
from aerolink.sim.scenarios import Scenario
from aerolink.sim.separation import ConflictProbe, following_caps, reset_velocity_caps
from aerolink.sim.state import AircraftState, FlightLeg, PadState, SimPosition, WindField, WorldState
from aerolink.sim.telemetry import telemetry_record
from aerolink.sim.traffic import TrafficIndex

VIEW_RADIUS_M = 15_000.0
MAX_WAIT_TO_DEPART_S = 900.0
MAX_FLIGHT_S = 3 * 3600.0
YIELD_MARGIN_M = 150.0
DEMO_FLIGHT_TIMEOUT_S = 10.0  # the simulations behind ``POST /api/flights`` must answer within this


class DemoFlightUnavailable(Exception):
    """The simulation raised unexpectedly or took longer than ``DEMO_FLIGHT_TIMEOUT_S``: the flight is not started."""


async def run_demo_simulation[T](work: Callable[[], T], timeout_s: float | None = None) -> T:
    """Run ``work`` (the demo flight simulations) in a worker thread with a time limit. ``DemoFlightError`` (the route
    cannot be flown) passes through; a timeout or any other exception is ``DemoFlightUnavailable``. A timed-out thread
    cannot be stopped: it finishes in the background and its result is dropped."""
    limit = DEMO_FLIGHT_TIMEOUT_S if timeout_s is None else timeout_s
    try:
        return await asyncio.wait_for(asyncio.to_thread(work), limit)
    except (DemoFlightError, SwitchPointPassed):
        raise
    except TimeoutError as e:
        raise DemoFlightUnavailable(f"the demo flight simulation took longer than {limit:g} s") from e
    except Exception as e:
        raise DemoFlightUnavailable(f"the demo flight simulation failed: {type(e).__name__}") from e


class DemoFlightError(Exception):
    """The flight cannot be simulated (for example the route does not fit one charge)."""


class SwitchPointPassed(Exception):
    """The aircraft is already past the switch node (it crossed it before the switch time)."""


# --- recording the scripted run ------------------------------------------------------------------------------
@dataclass
class Frame:
    t: float
    aircraft: dict[str, AircraftState]  # shallow copies: scalar fields are the scripted world's at this step
    pads: dict[str, PadState]  # copies with their own lists
    gust: float


@dataclass
class ScriptedTimeline:
    scenario: Scenario
    seed: int
    frames: list[Frame] = field(default_factory=list)  # frames[i] is the world after step i + 1, at t = (i + 1) * dt

    def frame_at(self, t: float) -> Frame:
        """The scripted world at sim time ``t`` (wrapping at the scenario's end)."""
        n = len(self.frames)
        i = int(round(t / self.scenario.dt_s)) - 1
        return self.frames[i % n]


def _copy_pads(pads: dict[str, PadState]) -> dict[str, PadState]:
    out = {}
    for k, p in pads.items():
        q = copy.copy(p)
        q.occupants, q.queue = list(p.occupants), list(p.queue)
        q.stand_occupants, q.bookings = list(p.stand_occupants), list(p.bookings)
        out[k] = q
    return out


class FrameRecorder:
    """The scripted run's advisor (the shortest-path baseline, as ``run_simulation`` defaults to) that also records a
    frame after every controller step. It hooks in through the engine's ``bind`` convention and changes nothing."""

    def __init__(self, network: Network, scenario: Scenario, timeline: ScriptedTimeline):
        self._inner = ShortestPathAdvisor(network, k=scenario.route_options)
        self.timeline = timeline

    def request_routes(self, origin: str, destination: str, t_s: float) -> list[list[str]]:
        return self._inner.request_routes(origin, destination, t_s)

    def bind(self, world: WorldState, controller) -> None:
        step = controller.step
        timeline = self.timeline

        def recording_step() -> None:
            step()
            timeline.frames.append(
                Frame(
                    world.t,
                    {a: copy.copy(ac) for a, ac in world.aircraft.items()},
                    _copy_pads(world.pads),
                    world.wind.gust,
                )
            )

        controller.step = recording_step


def record_scripted(
    network: Network, scenario: Scenario, seed: int | None = None
) -> tuple[SimulationResult, ScriptedTimeline]:
    """Run the scenario offline (pure, deterministic) and keep its frames. The result equals a plain
    ``run_simulation(network, scenario, seed, record_truth=True)``."""
    seed = scenario.seed if seed is None else seed
    timeline = ScriptedTimeline(scenario, seed)
    result = run_simulation(network, scenario, seed, FrameRecorder(network, scenario, timeline), True)
    return result, timeline


# --- the demo aircraft's flight ----------------------------------------------------------------------------------
class _FixedPath:
    def __init__(self, path: list[str]):
        self.path = path

    def request_routes(self, origin: str, destination: str, t_s: float) -> list[list[str]]:
        return [list(self.path)] if origin == self.path[0] and destination == self.path[-1] else []


@dataclass
class DemoFlight:
    path: list[str]
    t0: float  # sim time the pilot selected the route
    departed_t: float | None
    arrived_t: float  # sim time of touchdown
    records: list[tuple[float, dict]]  # (sim time, telemetry record) from t0 to touchdown, one per step
    min_gap_m: float  # closest horizontal approach to a scripted aircraft that was also within the vertical minimum
    losses: int  # steps with a scripted aircraft inside both separation minima (the demo aircraft is meant to yield)
    holds_s: float  # time spent holding for the pad
    switched_t: float | None = None  # sim time the aircraft crossed the switch node and took the new legs

    @property
    def travel_time_s(self) -> float:
        return self.arrived_t - self.t0


def _controller_cfg(scenario: Scenario) -> ControllerConfig:
    clock = SimClock.from_iso(scenario.start_time, dt_s=scenario.dt_s)
    return ControllerConfig(
        dt_s=scenario.dt_s,
        start_local_hour=clock.local_hour(),
        turnaround_s=scenario.pad_turnaround_time_s,
        max_hold_s=scenario.max_hold_s,
        cruise_speed_sigma=scenario.cruise_speed_sigma,
        demand=scenario.demand,
        world=scenario.world,
        separation=scenario.separation,
        energy=scenario.energy,
        pad_booking=scenario.pad_booking,
        schedule=scenario.schedule,
        background_traffic=scenario.background_traffic,
    )


def _hdist_m(a: SimPosition, b: SimPosition) -> float:
    k = math.cos(math.radians((a.lat + b.lat) / 2))
    return math.hypot((b.lat - a.lat) * 111_320.0, (b.lon - a.lon) * 111_320.0 * k)


class _SwitchingPilot(Pilot):
    """A pilot that, at ``switch_node`` (an intermediate node of its path) at or after ``t_switch``, continues on the
    legs of ``new_path`` from that node. Crossing the node earlier raises ``SwitchPointPassed``."""

    def __init__(self, *args, switch: tuple[float, str, list[str]]):
        super().__init__(*args)
        self.t_switch, self.switch_node, self.new_path = switch
        self.switched_t: float | None = None

    def on_node(self, node: str) -> list[FlightLeg] | None:
        super().on_node(node)
        if node != self.switch_node or self.switched_t is not None:
            return None
        if self.world.t < self.t_switch:
            raise SwitchPointPassed(f"{node} was crossed at t={self.world.t:g}, before the switch at {self.t_switch:g}")
        ac = self.ac
        plan = ac.active_flight
        assert plan is not None
        speed = ac.legs[ac.leg_index - 1].planned_speed_mps  # the leg the aircraft just finished
        self.switched_t = self.world.t
        plan.path = list(self.new_path)
        return self._legs(self.new_path[self.new_path.index(node) :], speed)


def fly_demo(
    network: Network,
    timeline: ScriptedTimeline,
    aircraft_id: str,
    path: list[str],
    t0: float,
    switch: tuple[float, str, list[str]] | None = None,
) -> DemoFlight:
    """Fly ``aircraft_id`` along ``path`` from sim time ``t0``, one-way against the scripted run. Deterministic: the
    same (scenario, seed, aircraft, path, t0) gives the same flight.

    ``switch = (t_switch, switch_node, new_path)`` moves the flight onto ``new_path`` (the full route, equal to ``path``
    up to ``switch_node``, same destination) when it crosses ``switch_node`` at sim time >= ``t_switch``. The seeds do
    not depend on the switch, so every record before ``DemoFlight.switched_t`` equals the unswitched flight's.
    Raises ``SwitchPointPassed`` when the node was crossed earlier, ``ValueError`` for an impossible switch."""
    if switch is not None:
        _, node, new_path = switch
        if node not in path[1:-1]:
            raise ValueError(f"switch node {node!r} is not an intermediate node of the path")
        i = path.index(node)
        if new_path[: i + 1] != path[: i + 1] or new_path[-1] != path[-1]:
            raise ValueError("the new path must equal the path up to the switch node and end at the same destination")
    scenario, seed = timeline.scenario, timeline.seed
    dt = scenario.dt_s
    cfg = _controller_cfg(scenario)
    start = datetime.fromisoformat(scenario.start_time)
    streams = np.random.SeedSequence([int(seed), 0xD3A1, int(round(t0 * 1000)) & 0x7FFFFFFF, sum(aircraft_id.encode())])
    s_beh, s_tel, s_world = streams.spawn(3)
    origin = path[0]
    d = AircraftState(
        aircraft_id=aircraft_id,
        home_node=origin,
        status="parked",
        current_node=origin,
        position=pad_position(network, origin),
        on_stand=True,  # waits for a free pad slot to depart from, like any aircraft on a stand
        rng=np.random.default_rng(s_beh),
        telemetry_rng=np.random.default_rng(s_tel),
        demo=True,
    )
    wind = WindField(
        speed_mps=scenario.wind.speed_mps,
        direction_deg=scenario.wind.direction_deg,
        gust_fraction=scenario.wind.gust_fraction,
    )
    world = WorldState(t=t0, aircraft={aircraft_id: d}, pads={}, rng=np.random.default_rng(s_world), wind=wind)
    pilot = (
        Pilot(aircraft_id, network, world, _FixedPath(path), cfg)
        if switch is None
        else _SwitchingPilot(aircraft_id, network, world, _FixedPath(path), cfg, switch=switch)
    )
    sep = scenario.separation
    probe = ConflictProbe(network, sep) if scenario.world.separation else None
    member: dict[str, set[str]] = {}  # pad -> which of its lists the demo aircraft is in: queue, occupants, stands
    records: list[tuple[float, dict]] = []
    min_gap, losses, departed_t, hold_start, holds = math.inf, 0, None, None, 0.0
    t = t0
    for _ in range(int(MAX_FLIGHT_S / dt)):
        t += dt
        frame = timeline.frame_at(t)
        world.t = t
        world.wind.gust = frame.gust
        near = {
            a: copy.copy(ac)
            for a, ac in frame.aircraft.items()
            if not ac.demo and _hdist_m(d.position, ac.position) <= VIEW_RADIUS_M
        }
        pads = _copy_pads(frame.pads)
        for node, lists in member.items():
            pad = pads[node]
            if "queue" in lists:
                pad.queue.append(aircraft_id)
            if "occupants" in lists:
                pad.occupants.append(aircraft_id)
            if "stands" in lists:
                pad.stand_occupants.append(aircraft_id)
        world.aircraft = {**near, aircraft_id: d}
        world.pads = pads
        for nid in sorted(pads):  # pads hand free slots to queued aircraft, first come first served
            pad = pads[nid]
            if aircraft_id not in pad.queue:
                continue
            for aid in padlib.grant_from_queue(pad):
                if aid == aircraft_id:
                    d.pad_cleared = True
                    if d.hold_start_s is not None:
                        holds += t - d.hold_start_s
                        if d.status == "holding":
                            d.status = "descending"
                        d.hold_start_s = None
        if probe is not None:
            following_caps(world, TrafficIndex(world.aircraft), sep)
            probe.caps(world)
        if d.airborne:  # yield: never close on a scripted aircraft inside the minimum separation
            for ac in near.values():
                if _hdist_m(d.position, ac.position) < sep.min_separation_m + YIELD_MARGIN_M and (
                    abs(ac.position.alt_msl_m - d.position.alt_msl_m) < sep.min_vertical_separation_m
                ):
                    d.velocity_cap_mps = 0.0
                    break
        if d.status == "parked":
            if departed_t is None:
                if pilot.depart(path[-1], purpose="passenger", request_t=t0):
                    departed_t = t
                elif t - t0 > MAX_WAIT_TO_DEPART_S:
                    raise DemoFlightError(
                        "the aircraft could not depart (route does not fit its charge or no pad slot)"
                    )
        elif d.status == "turnaround":
            pass
        elif d.status == "landing":
            pilot.landing()
        elif d.status == "holding":
            pilot.holding()
        else:
            pilot.fly(dt)
        if isinstance(pilot, _SwitchingPilot) and pilot.switched_t is not None:
            plan = d.active_flight
            if plan is not None and plan.diverted:
                raise DemoFlightError("the new route does not fit the remaining charge")
        reset_velocity_caps(world.aircraft)
        if d.status == "holding" and hold_start is None:
            hold_start = t
        member = {}
        for nid, pad in pads.items():
            lists = set()
            if aircraft_id in pad.queue:
                lists.add("queue")
            if aircraft_id in pad.occupants:
                lists.add("occupants")
            if aircraft_id in pad.stand_occupants:
                lists.add("stands")
            if lists:
                member[nid] = lists
        if d.airborne:
            for ac in near.values():
                h = _hdist_m(d.position, ac.position)
                if ac.airborne and abs(ac.position.alt_msl_m - d.position.alt_msl_m) < sep.min_vertical_separation_m:
                    min_gap = min(min_gap, h)
                    losses += h < sep.min_separation_m
        rec = telemetry_record(d, start + timedelta(seconds=t), scenario.telemetry_noise)
        if rec is not None:
            records.append((t, rec))
        if departed_t is not None and d.status == "turnaround":
            switched_t = pilot.switched_t if isinstance(pilot, _SwitchingPilot) else None
            final = list(switch[2]) if switch is not None else list(path)
            return DemoFlight(final, t0, departed_t, t, records, min_gap, losses, holds, switched_t)
    raise DemoFlightError("the flight did not land within three hours of simulated time")
