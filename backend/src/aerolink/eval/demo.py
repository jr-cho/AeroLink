"""The demo O/D check (EPIC-08 P2.3): where the AI's pre-departure recommendation differs from shortest path, and
what a flight on each route would take.

Two measurements, both deterministic:

* **The recommendation.** One run of the scenario with the shortest-path advisor (the scripted traffic, which never
  reacts to anyone) feeds a ``TrafficObserver`` with the telemetry the live service would also have. At any time
  ``t0`` the AI engine (``aerolink-gbm``) is asked for routes with the planned flights and the observation **as of
  ``t0``** (nothing later is used).
* **The flight.** ``sim/demo_flight.fly_demo`` (EPIC-04's, read-only here) flies the judge's flight one-way through
  the simulator against the recorded scripted traffic, so its time and its loss-of-separation steps are what the
  live demo will show. ``flight_time_s`` is a lighter physics-only estimate (one aircraft alone), kept as a check.

The slowdown is read only by the simulator's physics, never by the engine.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime

import numpy as np

from aerolink.forecast.features import build_observation
from aerolink.forecast.gbm import GBMForecaster
from aerolink.network import Network
from aerolink.routing.aerolink import AeroLinkAdvisor, AeroLinkConfig
from aerolink.sim.demo_flight import DemoFlight, DemoFlightError, ScriptedTimeline, fly_demo
from aerolink.sim.demo_flight import record_scripted as record_frames
from aerolink.sim.fleet import pad_position
from aerolink.sim.pads import LANDING_DURATION_S
from aerolink.sim.physics import advance, build_legs
from aerolink.sim.runner import SimulationResult
from aerolink.sim.scenarios import Scenario
from aerolink.sim.state import AircraftState, FlightPlan, WindField
from aerolink.sim.world_config import slowdown_factor
from aerolink.vehicle import VEHICLE

DEMO_ORIGIN = "ev-lal"  # a demo aircraft (demo-01) parks here
DEMO_DESTINATION = "ev-water-st"
DEMO_AIRCRAFT = "demo-01"
MARGIN_S = 60.0  # the AI route must beat the shortest by at least this much for a time to count as a win
SAMPLE_STEP_S = 60.0  # resolution of ``window_s``
MAX_FLIGHT_S = 3 * 3600.0


def flight_time_s(network: Network, scenario: Scenario, path: list[str], t0: float) -> float:
    """Departure at ``t0`` to the end of the landing, one aircraft alone on ``path`` (see the module docstring)."""
    rng = np.random.default_rng(0)
    ac = AircraftState(
        aircraft_id="ghost",
        home_node=path[0],
        status="climbing",
        current_node=None,
        position=pad_position(network, path[0]),
        rng=rng,
        telemetry_rng=rng,
    )
    ac.legs = build_legs(path, network, VEHICLE.cruise_speed_mps, directional=True)
    wind = WindField(speed_mps=scenario.wind.speed_mps, direction_deg=scenario.wind.direction_deg, gust_fraction=0.0)
    dt = scenario.dt_s
    t = t0
    for _ in range(int(MAX_FLIGHT_S / dt)):
        t += dt
        leg = ac.leg
        factor = slowdown_factor(scenario.corridor_slowdowns, leg.edge.edge_id, t) if leg is not None else 1.0
        result = advance(ac, wind, dt, 0.0, speed_factor=factor)
        if result.at_stop and ac.remaining_route_m() <= 1e-6:
            return t - t0 + LANDING_DURATION_S
    raise RuntimeError("the probe flight did not finish")


@dataclass
class ScriptedWorld:
    """The shortest-path run of a scenario, its frames (for the demo flight) and its telemetry tracks."""

    network: Network
    scenario: Scenario
    result: SimulationResult
    timeline: ScriptedTimeline
    tracks: dict[str, list[tuple[float, float, float, float, float]]]  # aircraft -> (t, lat, lon, alt, speed)
    arrivals: dict[str, float]  # flight id -> arrival time

    def planned_at(self, t_s: float) -> list[FlightPlan]:
        """The flights in the air at ``t_s`` (the traffic picture the engine plans against)."""
        return [
            p
            for p in self.result.final_world.planned
            if p.departure_time <= t_s < self.arrivals.get(str(p.flight_id), math.inf)
        ]


def _tracks(result: SimulationResult) -> dict[str, list[tuple[float, float, float, float, float]]]:
    start = datetime.fromisoformat(result.scenario.start_time)
    tracks: dict[str, list[tuple[float, float, float, float, float]]] = {}
    for r in result.telemetry:
        t = (datetime.fromisoformat(r["timestamp"].replace("Z", "+00:00")) - start).total_seconds()
        tracks.setdefault(r["aircraft_id"], []).append((t, r["lat"], r["lon"], r["alt_m"], r["ground_speed_mps"]))
    return tracks


def record_scripted(network: Network, scenario: Scenario) -> ScriptedWorld:
    """Run ``scenario`` once with the shortest-path advisor (the scripted traffic, which never reacts to anyone)."""
    result, timeline = record_frames(network, scenario)
    arrivals = {e["flight_id"]: e["t"] for e in result.events if e["kind"] == "arrival" and "flight_id" in e}
    return ScriptedWorld(network, scenario, result, timeline, _tracks(result), arrivals)


def start_local_hour(scenario: Scenario) -> float:
    start = datetime.fromisoformat(scenario.start_time)
    return start.hour + start.minute / 60.0 + start.second / 3600.0


def recommend(
    world: ScriptedWorld,
    forecaster: GBMForecaster,
    origin: str,
    destination: str,
    t0: float,
    cfg: AeroLinkConfig | None = None,
    use_observations: bool = True,
) -> tuple[list[str], list[str], bool]:
    """(the AI engine's best path, the shortest path, whether every offered option fits one charge) for a request at
    ``t0`` against the scripted world."""
    advisor = AeroLinkAdvisor(world.network, forecaster, cfg, k=world.scenario.route_options)
    advisor.start_local_hour = start_local_hour(world.scenario)
    observed = build_observation(world.network, world.tracks, t0) if use_observations else None
    options = advisor.request_routes(origin, destination, t0, planned=world.planned_at(t0), observed=observed)
    fits = all(advisor.fits_one_charge(o.path) for o in options)
    return options[0].path, world.network.shortest_paths(origin, destination, k=1)[0], fits


@dataclass
class DemoSample:
    t0: float
    ai_path: list[str]
    shortest_path: list[str]
    differs: bool
    ai_time_s: float
    shortest_time_s: float
    ai_losses: int = 0  # steps with a scripted aircraft inside both separation minima, on each route
    shortest_losses: int = 0
    fits: bool = True  # every option the engine offered fits one charge
    flyable: bool = True  # the demo aircraft could depart and land on both routes

    @property
    def win(self) -> bool:
        return (
            self.differs
            and self.shortest_time_s - self.ai_time_s >= MARGIN_S
            and self.ai_losses == 0
            and self.shortest_losses == 0
            and self.fits
            and self.flyable
        )


def sample_demo(
    world: ScriptedWorld,
    forecaster: GBMForecaster,
    origin: str,
    destination: str,
    t0: float,
    method: str = "ai",
    cfg: AeroLinkConfig | None = None,
    use_observations: bool = True,
) -> DemoSample:
    """The recommendation at ``t0`` and the two flights. ``method='shortest'`` forces the control (never differs)."""
    ai_path, shortest, fits = recommend(world, forecaster, origin, destination, t0, cfg, use_observations)
    if method == "shortest":
        ai_path = shortest
    try:
        f_short: DemoFlight = fly_demo(world.network, world.timeline, DEMO_AIRCRAFT, shortest, t0)
        f_ai = f_short if ai_path == shortest else fly_demo(world.network, world.timeline, DEMO_AIRCRAFT, ai_path, t0)
    except DemoFlightError:
        return DemoSample(t0, ai_path, shortest, ai_path != shortest, math.inf, math.inf, 0, 0, fits, flyable=False)
    return DemoSample(
        t0,
        ai_path,
        shortest,
        ai_path != shortest,
        f_ai.travel_time_s,
        f_short.travel_time_s,
        f_ai.losses,
        f_short.losses,
        fits,
    )


def demo_window(samples: list[DemoSample]) -> tuple[float, float] | None:
    """The longest run of consecutive winning samples as ``(first t0, last t0)``; None if there is none."""
    best: tuple[float, float] | None = None
    run_start: float | None = None
    prev: float | None = None
    for s in samples:
        if s.win:
            if run_start is None:
                run_start = s.t0
            prev = s.t0
            if best is None or prev - run_start > best[1] - best[0]:
                best = (run_start, prev)
        else:
            run_start = None
    return best
