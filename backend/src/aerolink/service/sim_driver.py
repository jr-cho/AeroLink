"""The in-process simulator (PLAN-Simplify D10): replays a scenario into ``Runtime.ingest``, paced to wall clock x
SIM_SPEED.

The scenario runs offline first (``record_scripted``: the pure ``run_simulation`` plus one frame per step) in a worker
thread, then its telemetry is replayed through the same ``ingest`` the HTTP endpoint uses. The first minutes are run
separately and replayed at once, so aircraft appear within a second of startup while the full run finishes.

* At each simulated departure the driver asks the planner for routes and selects the option whose path is the flown
  path, so scripted flights show up as planned flights (``source = "sim"``); a landing marks the flight landed.
* An idle demo aircraft whose pilot selected a route is flown by ``sim.demo_flight`` (one-way against the scripted
  run) plus a counterfactual on the other route; its telemetry replaces the idle reports until the flight ends, and the
  landing records the result. A demo aircraft never moves otherwise; a ``unit`` aircraft is never touched.
* Telemetry timestamps are wall-clock times: a record simulated ``s`` seconds into the lap is stamped
  ``lap start + s / SIM_SPEED``, so the live view shows aircraft ``SIM_SPEED`` times faster than real flight time.
"""

from __future__ import annotations

import asyncio
import bisect
import dataclasses
import logging
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4

from aerolink import contracts as c
from aerolink.contracts import SCHEMA_VERSION, Telemetry
from aerolink.service.devices import demo_callsign
from aerolink.service.planner import ts
from aerolink.service.runtime import Runtime
from aerolink.sim.demo_flight import (
    DemoFlight,
    DemoFlightError,
    DemoFlightUnavailable,
    ScriptedTimeline,
    SwitchPointPassed,
    fly_demo,
    record_scripted,
    run_demo_simulation,
)
from aerolink.sim.fleet import pad_position
from aerolink.sim.runner import SimulationResult
from aerolink.sim.scenarios import Scenario, load_scenario
from aerolink.sim.state import ON_PAD

log = logging.getLogger("aerolink.sim")
TICK_S = 0.1
PREFIX_S = 300.0  # simulated seconds replayed while the full run is still being computed
SWITCH_LEAD_S = 5.0  # sim seconds ahead of the replay a route switch takes effect (covers the simulation time)
IDLE_REPORT_S = 1.0  # a parked demo aircraft that left the scripted replay reports this often (wall seconds)


def _t(rec: dict[str, Any], start: datetime) -> float:
    return (datetime.fromisoformat(rec["timestamp"].replace("Z", "+00:00")) - start).total_seconds()


def demo_homes(scenario: Scenario) -> dict[str, str]:
    """``{demo-01: site, ...}``: the idle demo aircraft of a scenario (ids assigned in sorted-site order, as the
    simulator does)."""
    out: dict[str, str] = {}
    for site in sorted(scenario.demo_aircraft):
        for _ in range(scenario.demo_aircraft[site]):
            out[f"demo-{len(out) + 1:02d}"] = site
    return out


@dataclass
class Action:
    t: float  # simulated seconds from the scenario start
    kind: str  # tel | depart | land
    aircraft_id: str
    record: dict[str, Any] | None = None
    path: tuple[str, ...] = ()


def build_schedule(result: SimulationResult) -> list[Action]:
    """Telemetry (airborne, idle demo and parked scripted aircraft), departures and landings, in send order."""
    start = datetime.fromisoformat(result.scenario.start_time)
    out = [Action(_t(r, start), "tel", r["aircraft_id"], record=r) for r in result.telemetry]
    for row in result.truth:  # scripted aircraft on a pad report too (the idle demo aircraft already do)
        if row["status"] in ON_PAD and not row["aircraft_id"].startswith("demo-"):
            out.append(
                Action(
                    row["t"],
                    "tel",
                    row["aircraft_id"],
                    record={
                        "schema_version": SCHEMA_VERSION,
                        "aircraft_id": row["aircraft_id"],
                        "timestamp": (start + timedelta(seconds=row["t"])).isoformat().replace("+00:00", "Z"),
                        "lat": row["lat"],
                        "lon": row["lon"],
                        "alt_m": row["alt_msl_m"],
                        "heading_deg": row["heading_deg"] % 360.0,
                        "ground_speed_mps": 0.0,
                        "vertical_speed_mps": 0.0,
                        "fix": "3d",
                        "hdop": 0.9,
                    },
                )
            )
    for e in result.events:
        if e["kind"] == "departure":
            out.append(Action(e["t"] + 0.5, "depart", e["aircraft_id"], path=tuple(e["path"])))
        elif e["kind"] == "arrival":
            out.append(Action(e["t"] + 0.5, "land", e["aircraft_id"]))
    out.sort(key=lambda a: a.t)  # stable: telemetry stays ahead of the report it triggers
    return out


@dataclass
class DemoRun:
    flight_id: str
    aircraft_id: str
    origin: str
    destination: str
    flight: DemoFlight
    alternative: DemoFlight | None
    chosen: c.RouteOption
    alternative_role: str | None
    alternative_option: c.RouteOption | None
    alternative_reason: str | None
    started_wall: float  # time.monotonic() when selected
    departure_s: float  # unix seconds when selected
    predicted_eta_s: float
    times: list[float] = field(default_factory=list)  # sim times of the records, for bisect
    fed: int = 0


class SimDriver:
    def __init__(self, rt: Runtime):
        self.rt = rt
        self.network = rt.planner.network
        self.scenario: Scenario | None = None
        self.scenario_name = rt.settings.sim_scenario
        self.state = "stopped"
        self.timeline: ScriptedTimeline | None = None
        self.schedule: list[Action] = []
        self._times: list[float] = []
        self.speed = rt.settings.sim_speed
        self._lap_start = time.monotonic()  # wall time of the current lap's t=0
        self._lap_wall = datetime.now(UTC)
        self.sim_time_s = 0.0
        self._cursor = 0
        self._task: asyncio.Task[None] | None = None
        self._tasks: set[asyncio.Task[Any]] = set()
        self.demo_node: dict[str, str] = {}  # demo aircraft -> the site it is parked at
        self.taken: set[str] = set()  # demo aircraft flown by a demo run (their scripted idle reports are skipped)
        self.runs: dict[str, DemoRun] = {}  # flight id -> run
        self._last_idle: dict[str, float] = {}
        self.laps = 0

    # --- lifecycle ----------------------------------------------------------------------------------------------
    def scenario_names(self) -> list[str]:
        return sorted(p.stem for p in self.rt.settings.scenarios_dir.glob("*.yaml"))

    async def start(self, name: str) -> None:
        path = self.rt.settings.scenarios_dir / f"{name}.yaml"
        self.state = "starting"
        scenario = await asyncio.to_thread(load_scenario, path)
        seed = self.rt.settings.sim_seed
        self.scenario, self.scenario_name = scenario, name
        self.timeline, self.schedule, self._times, self._cursor = None, [], [], 0
        self._lap_start, self._lap_wall, self.sim_time_s, self.laps = time.monotonic(), datetime.now(UTC), 0.0, 0
        self.runs.clear()
        self.taken.clear()
        prefix = dataclasses.replace(scenario, duration_s=min(PREFIX_S, scenario.duration_s))
        result, _ = await asyncio.to_thread(record_scripted, self.network, prefix, seed)
        self._set_schedule(build_schedule(result))
        self.demo_node = demo_homes(scenario)
        await self.rt.store.upsert_demo_aircraft([(a, demo_callsign(a)) for a in sorted(self.demo_node)])
        await self.rt.refresh_registry()
        self.state = "running"
        self._task = asyncio.create_task(self._run(), name="sim-replay")
        full = asyncio.create_task(self._compute_full(scenario, seed, name))
        self._tasks.add(full)
        full.add_done_callback(self._tasks.discard)
        log.info("simulator started: %s (speed %.1f)", name, self.speed)

    def _set_schedule(self, actions: list[Action]) -> None:
        self.schedule, self._times = actions, [a.t for a in actions]

    async def _compute_full(self, scenario: Scenario, seed: int | None, name: str) -> None:
        try:
            result, timeline = await asyncio.to_thread(record_scripted, self.network, scenario, seed)
        except Exception:
            log.exception("full simulation of %s failed", name)
            self.state = "error"
            return
        if self.scenario_name != name or self.scenario is not scenario:
            return  # switched meanwhile
        actions = build_schedule(result)
        self.timeline = timeline
        times = [a.t for a in actions]
        self._cursor = bisect.bisect_right(times, self._cursor_time())  # continue where the prefix replay is
        self._set_schedule(actions)
        log.info("full simulation of %s ready (%d telemetry records)", name, len(result.telemetry))

    def _cursor_time(self) -> float:
        return self._elapsed_sim()

    def _elapsed_sim(self) -> float:
        return (time.monotonic() - self._lap_start) * self.speed

    async def stop(self) -> None:
        tasks = [t for t in [self._task, *self._tasks] if t is not None and t is not asyncio.current_task()]
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self._task, self.state = None, "stopped"
        self._tasks.clear()

    async def switch(self, name: str) -> None:
        """Switch scenario, or restart the current one: every scripted aircraft leaves, every flight ends, every demo
        aircraft is back at its home pad and idle."""
        await self.stop()
        for aid in [a for a in self.rt.live.tracks if self.rt.kind_of(a) != "unit"]:
            self.rt.live.drop(aid)
        for row in list(self.rt.active_flights()):
            await self.rt.set_flight(row["flight_id"], status="ended")
        self.runs.clear()
        self.taken.clear()
        self.demo_node.clear()
        await self.start(name)

    # --- the replay loop -----------------------------------------------------------------------------------------
    async def _run(self) -> None:
        sc = self.scenario
        assert sc is not None
        while True:
            now_sim = self._elapsed_sim()
            if now_sim >= sc.duration_s:
                await self._next_lap()
                continue
            self.sim_time_s = now_sim
            end = bisect.bisect_right(self._times, now_sim)
            batch = self.schedule[self._cursor : end]
            self._cursor = end
            if batch:
                self._apply(batch)
            self._feed_demo_runs()
            self._idle_reports()
            await asyncio.sleep(TICK_S)

    async def _next_lap(self) -> None:
        """The scenario ended: the scripted flights end with it, the next lap starts (the demo flights go on)."""
        self.laps += 1
        sc = self.scenario
        assert sc is not None
        for row in list(self.rt.active_flights()):
            if row["source"] == "sim":
                await self.rt.set_flight(row["flight_id"], status="landed", landed_at_s=time.time())
        self._lap_start += sc.duration_s / self.speed
        self._lap_wall += timedelta(seconds=sc.duration_s / self.speed)
        self._cursor = 0

    def _stamp(self, sim_t: float) -> datetime:
        return self._lap_wall + timedelta(seconds=sim_t / self.speed)

    def _apply(self, batch: list[Action]) -> None:
        records: list[Telemetry] = []
        for a in batch:
            if a.kind == "tel" and a.record is not None:
                if a.aircraft_id in self.taken:
                    continue
                records.append(Telemetry.model_validate({**a.record, "timestamp": self._stamp(a.t)}, strict=False))
            elif a.kind == "depart":
                self._spawn(self._report_departure(a.aircraft_id, list(a.path)))
            elif a.kind == "land":
                self._spawn(self._report_landing(a.aircraft_id))
        if records:
            self.rt.ingest(records)

    def _spawn(self, coro) -> None:
        task = asyncio.create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    # --- scripted flights become planned flights -------------------------------------------------------------------
    async def _report_departure(self, aircraft_id: str, path: list[str]) -> None:
        if aircraft_id in self.taken or len(path) < 2:
            return
        now, planned = datetime.now(UTC), self.rt.plans()
        try:
            resp = await asyncio.to_thread(
                self.rt.planner.plan_v5,
                request_id=uuid4(),
                aircraft_id=aircraft_id,
                origin=path[0],
                destination=path[-1],
                now=now,
                planned=planned,
            )
            option = next((o for o in resp.options if o.path == path), None)
            if option is None:
                option = await asyncio.to_thread(self.rt.planner.option_for_path, path, now.timestamp(), planned)
            await self.rt.add_flight(
                aircraft_id=aircraft_id,
                source="sim",
                request_id=str(resp.request_id),
                option=option,
                departure_s=now.timestamp(),
                status="flying",
            )
        except Exception:
            log.exception("could not record the scripted flight of %s", aircraft_id)

    async def _report_landing(self, aircraft_id: str) -> None:
        for row in self.rt.active_flights():
            if row["aircraft_id"] == aircraft_id and row["source"] == "sim":
                await self.rt.set_flight(row["flight_id"], status="landed", landed_at_s=time.time())

    # --- a pilot's flight of a demo aircraft
    def can_fly(self, aircraft_id: str) -> bool:
        busy = any(r.aircraft_id == aircraft_id for r in self.runs.values())
        return self.timeline is not None and aircraft_id in self.demo_node and not busy

    def position_node(self, aircraft_id: str) -> str | None:
        return self.demo_node.get(aircraft_id)

    async def start_demo_flight(
        self,
        aircraft_id: str,
        option: c.RouteOption,
        alternatives: list[tuple[str, c.RouteOption]],
        request_id: str,
    ) -> dict[str, Any]:
        """Simulate the chosen route and its counterfactual one-way (worker thread), then fly the chosen one.
        Raises DemoFlightError / RuntimeError when it cannot be flown."""
        if self.timeline is None or self.scenario is None:
            raise RuntimeError("the simulation is still starting")
        origin = self.demo_node[aircraft_id]
        if option.path[0] != origin:
            raise RuntimeError(f"{aircraft_id} is at {origin}, not at {option.path[0]}")
        t0 = self._elapsed_sim() % self.scenario.duration_s
        timeline = self.timeline

        def simulate() -> tuple[DemoFlight, tuple[str, c.RouteOption, DemoFlight] | None, str | None]:
            chosen = fly_demo(self.network, timeline, aircraft_id, list(option.path), t0)
            for role, alt in alternatives:  # the first candidate that can be flown is the counterfactual
                try:
                    return chosen, (role, alt, fly_demo(self.network, timeline, aircraft_id, list(alt.path), t0)), None
                except DemoFlightError as e:
                    log.warning("alternative route of %s cannot be simulated: %s", aircraft_id, e)
            reason = "no other option can be flown on one charge" if alternatives else "no other option was offered"
            return chosen, None, reason

        try:
            chosen, other, reason = await run_demo_simulation(simulate)
        except DemoFlightUnavailable as e:
            # the aircraft stays idle (nothing was recorded yet); /readyz counts it
            self.rt.demo_flight_failures += 1
            log.exception("demo flight of %s failed (%d so far): %s", aircraft_id, self.rt.demo_flight_failures, e)
            raise
        now = time.time()
        row = await self.rt.add_flight(
            aircraft_id=aircraft_id,
            source="pilot",
            request_id=request_id,
            option=option,
            departure_s=now,
            status="flying",
        )
        run = DemoRun(
            flight_id=row["flight_id"],
            aircraft_id=aircraft_id,
            origin=origin,
            destination=option.path[-1],
            flight=chosen,
            alternative=other[2] if other else None,
            chosen=option,
            alternative_role=other[0] if other else None,
            alternative_option=other[1] if other else None,
            alternative_reason=reason,
            started_wall=time.monotonic(),
            departure_s=now,
            predicted_eta_s=option.eta.time.timestamp(),
            times=[t for t, _ in chosen.records],
        )
        self.runs[row["flight_id"]] = run
        self.taken.add(aircraft_id)
        return row

    async def switch_demo_route(self, flight_id: str, new_option: c.RouteOption, switch_node: str) -> None:
        """Move the demo flight onto ``new_option`` (a path that leaves the current one at ``switch_node`` ahead and
        reaches the same destination). The route flown so far stays the counterfactual (role ``original``). One
        switch per flight: a second request raises ``SwitchPointPassed``. Raises RuntimeError without a flight in
        progress, ``SwitchPointPassed`` when the aircraft passed the node, ``DemoFlightError`` when the new route
        cannot be flown."""
        run = self.runs.get(flight_id)
        if run is None:
            raise RuntimeError("no demo flight in progress")
        timeline = self.timeline
        if timeline is None:
            raise RuntimeError("the simulation is still starting")
        if run.flight.switched_t is not None:
            raise SwitchPointPassed("this flight already switched its route once")
        t_switch = run.flight.t0 + (time.monotonic() - run.started_wall) * self.speed + SWITCH_LEAD_S
        base = run.flight

        def simulate() -> DemoFlight:
            return fly_demo(
                self.network,
                timeline,
                run.aircraft_id,
                list(base.path),
                base.t0,
                switch=(t_switch, switch_node, list(new_option.path)),
            )

        new = await run_demo_simulation(simulate)
        if self.runs.get(flight_id) is not run or run.flight is not base:
            raise RuntimeError("no demo flight in progress")
        assert new.switched_t is not None
        if (time.monotonic() - run.started_wall) * self.speed >= new.switched_t - base.t0:
            raise SwitchPointPassed(f"the aircraft passed {switch_node} while the new route was computed")
        if run.alternative_role != "original":
            run.alternative, run.alternative_option = run.flight, run.chosen
            run.alternative_role, run.alternative_reason = "original", None
        run.flight = new
        run.times = [t for t, _ in new.records]
        run.chosen = new_option
        run.predicted_eta_s = new_option.eta.time.timestamp()

    def _feed_demo_runs(self) -> None:
        for run in list(self.runs.values()):
            elapsed = (time.monotonic() - run.started_wall) * self.speed
            end = bisect.bisect_right([t - run.flight.t0 for t in run.times], elapsed)
            records = []
            for t, rec in run.flight.records[run.fed : end]:
                stamp = datetime.now(UTC) - timedelta(seconds=(elapsed - (t - run.flight.t0)) / self.speed)
                records.append(Telemetry.model_validate({**rec, "timestamp": stamp}, strict=False))
            run.fed = end
            if records:
                self.rt.ingest(records)
            if run.fed >= len(run.times):
                self.demo_node[run.aircraft_id] = run.destination  # idle at the destination from now on
                self._spawn(self._land_demo(run))
                self.runs.pop(run.flight_id, None)

    async def _land_demo(self, run: DemoRun) -> None:
        travel = run.flight.travel_time_s
        alt, alt_opt = run.alternative, run.alternative_option
        alternative = None
        if alt is not None and alt_opt is not None and run.alternative_role is not None:
            alternative = c.AlternativeResult(
                role=run.alternative_role,  # type: ignore
                is_recommended=alt_opt.is_recommended,
                is_shortest=alt_opt.is_shortest,
                travel_time_s=alt.travel_time_s,
                simulated=True,
            )
        result = c.FlightResult(
            chosen=c.ChosenResult(
                is_recommended=run.chosen.is_recommended,
                is_shortest=run.chosen.is_shortest,
                predicted_arrival=ts(run.predicted_eta_s),
                actual_arrival=ts(run.departure_s + travel),
                travel_time_s=travel,
            ),
            alternative=alternative,
            alternative_reason=None if alternative else (run.alternative_reason or "no alternative"),
            difference_s=alternative.travel_time_s - travel if alternative else None,
        ).model_dump(mode="json")
        await self.rt.set_flight(run.flight_id, status="landed", landed_at_s=run.departure_s + travel, result=result)

    async def end_demo_flight(self, flight_id: str) -> None:
        """Before landing: stop the simulated track; the aircraft is idle at the flight's origin pad; no result."""
        run = self.runs.pop(flight_id, None)
        if run is not None:
            self.demo_node[run.aircraft_id] = run.origin
        await self.rt.set_flight(flight_id, status="ended")

    def _idle_reports(self) -> None:
        """A demo aircraft out of the scripted replay reports from its pad (heading kept) once a second."""
        now = time.monotonic()
        records = []
        active = {r.aircraft_id for r in self.runs.values()}
        for aid in self.taken:
            if aid in active or now - self._last_idle.get(aid, 0.0) < IDLE_REPORT_S:
                continue
            self._last_idle[aid] = now
            node = self.demo_node[aid]
            pos = pad_position(self.network, node)
            prev = self.rt.live.tracks.get(aid)
            records.append(
                Telemetry(
                    schema_version="5.0",
                    aircraft_id=aid,
                    timestamp=datetime.now(UTC),
                    lat=pos.lat,
                    lon=pos.lon,
                    alt_m=pos.alt_msl_m,
                    heading_deg=prev.last.heading_deg if prev else 0.0,
                    ground_speed_mps=0.0,
                    vertical_speed_mps=0.0,
                    fix="3d",
                    hdop=0.9,
                )
            )
        if records:
            self.rt.ingest(records)


def scenario_file(settings, name: str) -> Path:
    return settings.scenarios_dir / f"{name}.yaml"
