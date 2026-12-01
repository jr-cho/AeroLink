"""Training samples from simulated flights (PLAN E5.3).

Runs the scenarios with several seeds and turns the noise-free per-second state
(``SimulationResult.truth``) into:

* position samples, the same shape as the real ones (``realdata.samples.PositionSamples``),
  plus graph context (distance to the next node, turn there, route left);
* ETA samples: features and the true time to reach the destination, for every 30 s of
  every completed flight. "Reach" means arriving at the site (holding or landing starts),
  so pad waits are left to the capacity model and not counted twice.
"""

from __future__ import annotations

import math
import zlib
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import numpy as np

from aerolink.forecast.features import (
    ETA_FEATURES,
    HISTORY_S,
    POSITION_HORIZONS_S,
    TrafficObserver,
    cv_speed,
    eta_query_row,
    eta_row,
    to_local,
)
from aerolink.network import Network
from aerolink.realdata.samples import PositionSamples
from aerolink.sim import load_scenario, run_simulation
from aerolink.sim.runner import SimulationResult
from aerolink.sim.world_config import CorridorSlowdown
from aerolink.vehicle import VEHICLE

AIRBORNE = {"climbing", "cruise", "descending", "holding", "landing"}
AT_SITE = {"holding", "landing"}


@dataclass
class EtaSamples:
    X: np.ndarray  # (N, len(ETA_FEATURES))
    y_log_ratio: np.ndarray  # (N,) log(actual remaining time / CV remaining time)
    cv_remaining_s: np.ndarray  # (N,)
    actual_remaining_s: np.ndarray  # (N,)
    group: np.ndarray  # (N,) flight id, for splitting
    slowed: np.ndarray  # (N,) bool: the flight's path met a scripted slowdown while it was flying (reporting only)

    def subset(self, mask: np.ndarray) -> EtaSamples:
        return EtaSamples(
            self.X[mask],
            self.y_log_ratio[mask],
            self.cv_remaining_s[mask],
            self.actual_remaining_s[mask],
            self.group[mask],
            self.slowed[mask],
        )

    @staticmethod
    def concat(parts: list[EtaSamples]) -> EtaSamples:
        if not parts:
            return EtaSamples(
                np.zeros((0, len(ETA_FEATURES))),
                np.zeros(0),
                np.zeros(0),
                np.zeros(0),
                np.zeros(0, str),
                np.zeros(0, bool),
            )
        return EtaSamples(*(np.concatenate([getattr(p, f) for p in parts]) for f in EtaSamples.__dataclass_fields__))


def random_slowdowns(
    network: Network,
    scenario_name: str,
    seed: int,
    duration_s: float,
    used_paths: list[list[str]],
    avoid: list[CorridorSlowdown],
) -> list[CorridorSlowdown]:
    """SYNTHETIC training slowdowns for one run (EPIC-08 P2.2): none in about half the runs, else one slowdown on 1-3
    consecutive edges of a path some flight of the run really flew (so there is traffic to observe it and to be
    slowed), random start, duration (1,200-7,200 s, i.e. 20-120 min) and speed factor.

    Driven only by (scenario name, seed) and the run's own flights, so training is reproducible. A draw that shares
    any edge with one of the ``avoid`` slowdowns (the demo's corridor) is redrawn: that corridor never appears in
    training.
    """
    rng = np.random.default_rng([seed, zlib.crc32(scenario_name.encode())])
    if rng.random() < 0.5 or not used_paths:
        return []
    avoid_edges = {e for a in avoid for e in a.edges}
    for _ in range(100):
        path = used_paths[int(rng.integers(0, len(used_paths)))]
        ids = [network.edge_between(u, v).edge_id for u, v in zip(path, path[1:], strict=False)]
        n = int(rng.integers(1, min(3, len(ids)) + 1))
        i = int(rng.integers(0, len(ids) - n + 1))
        edges = ids[i : i + n]
        start = float(rng.uniform(0.0, 0.4 * duration_s))
        length = float(rng.uniform(1200.0, 7200.0))
        factor = float(rng.uniform(0.3, 0.7))
        if avoid_edges & set(edges):
            continue
        return [CorridorSlowdown(f"train-{seed}", edges, round(start, 1), round(start + length, 1), round(factor, 3))]
    return []


def run_scenarios(
    network: Network, scenario_files: list[Path], seeds: list[int], random_slowdown: bool = False
) -> list[SimulationResult]:
    """Run every scenario at every seed. With ``random_slowdown`` each run's ``corridor_slowdowns`` is replaced by a
    random one (``random_slowdowns``) that never touches the corridor of the scenario files' own slowdowns. The
    scenario is first run without a slowdown to see which paths its flights use."""
    results = []
    for f in scenario_files:
        sc = load_scenario(f)
        own = list(sc.corridor_slowdowns)
        for s in seeds:
            if not random_slowdown:
                results.append(run_simulation(network, sc, seed=s))
                continue
            base = run_simulation(network, sc.with_overrides(corridor_slowdowns=[]), seed=s)
            used = [list(e["path"]) for e in base.events if e["kind"] == "departure" and len(e.get("path", [])) > 1]
            slow = random_slowdowns(network, sc.name, s, sc.duration_s, used, own)
            results.append(
                run_simulation(network, sc.with_overrides(corridor_slowdowns=slow), seed=s) if slow else base
            )
    return results


def is_junction(network: Network, node: str) -> bool:
    return network.graph.degree(node) >= 3


def _bearing(network: Network, a: str, b: str) -> float:
    na, nb = network.nodes[a], network.nodes[b]
    e, n = to_local(np.array([nb["lat"]]), np.array([nb["lon"]]), na["lat"], na["lon"])
    return math.degrees(math.atan2(float(e[0]), float(n[0]))) % 360.0


def graph_context(network: Network, path: list[str], lat: float, lon: float) -> tuple[dict[str, float], int]:
    """Graph features for an aircraft at (lat, lon) flying ``path``; also the index of the next node."""
    xs = np.array([network.nodes[n]["lon"] for n in path])
    ys = np.array([network.nodes[n]["lat"] for n in path])
    e, n = to_local(ys, xs, lat, lon)  # nodes relative to the aircraft
    best_i, best_d = 1, math.inf
    for i in range(1, len(path)):  # nearest leg (straight line between nodes)
        ax, ay, bx, by = e[i - 1], n[i - 1], e[i], n[i]
        dx, dy = bx - ax, by - ay
        u = 0.0 if dx == dy == 0 else max(0.0, min(1.0, -(ax * dx + ay * dy) / (dx * dx + dy * dy)))
        d = math.hypot(ax + u * dx, ay + u * dy)
        if d < best_d:
            best_i, best_d = i, d
    dist_next = float(math.hypot(e[best_i], n[best_i]))
    turn = 0.0
    if best_i + 1 < len(path):
        a = _bearing(network, path[best_i - 1], path[best_i])
        b = _bearing(network, path[best_i], path[best_i + 1])
        turn = abs((b - a + 180.0) % 360.0 - 180.0)
    remaining = dist_next + network.route_length_m(path[best_i:])
    return {"dist_next_node_m": dist_next, "turn_at_next_deg": turn, "remaining_route_m": remaining}, best_i


def _path_history(result: SimulationResult) -> dict[str, list[tuple[float, list[str] | None]]]:
    """Per aircraft: (time, current path or None) whenever the route changes."""
    hist: dict[str, list[tuple[float, list[str] | None]]] = {}
    for e in result.events:
        aid = e.get("aircraft_id")
        if aid is None:
            continue
        if e["kind"] == "departure":
            hist.setdefault(aid, []).append((e["t"], list(e["path"])))
        elif e["kind"] == "suggestion" and e.get("accepted"):
            hist.setdefault(aid, []).append((e["t"], list(e["path"])))
        elif e["kind"] == "arrival":
            hist.setdefault(aid, []).append((e["t"], None))
    return hist


def _path_at(changes: list[tuple[float, list[str] | None]], t: float) -> list[str] | None:
    current = None
    for tc, p in changes:
        if tc > t:
            break
        current = p
    return current


def _tracks(result: SimulationResult) -> dict[str, dict[str, np.ndarray]]:
    by: dict[str, list[dict]] = {}
    for r in result.truth:
        by.setdefault(r["aircraft_id"], []).append(r)
    out = {}
    for aid, rows in by.items():
        rows.sort(key=lambda r: r["t"])
        out[aid] = {
            "t": np.array([r["t"] for r in rows]),
            "xyz": np.array([[r["lat"], r["lon"], r["alt_msl_m"]] for r in rows]),
            "speed": np.array([r["velocity_mps"] for r in rows]),
            "status": np.array([r["status"] for r in rows]),
        }
    return out


def _start_hour(result: SimulationResult) -> float:
    start = datetime.fromisoformat(result.scenario.start_time)
    return start.hour + start.minute / 60.0


def add_noise(xyz: np.ndarray, rng: np.random.Generator, sigma_m: float) -> np.ndarray:
    """Horizontal GPS-like noise (metres), like the simulator's telemetry noise."""
    out = xyz.copy()
    out[:, 0] += np.degrees(rng.normal(0.0, sigma_m, len(xyz)) / 6_371_008.8)
    out[:, 1] += np.degrees(rng.normal(0.0, sigma_m, len(xyz)) / (6_371_008.8 * math.cos(math.radians(xyz[0, 0]))))
    return out


def position_samples(
    results: list[SimulationResult], network: Network, stride_s: int = 30, noise_m: float = 5.0, seed: int = 0
) -> tuple[PositionSamples, list[dict[str, float]]]:
    """Position samples from every airborne stretch of every simulated aircraft (1 s steps).

    The truth is noise-free, so ``noise_m`` of position noise is added (5 m, as in the
    scenarios' telemetry), like a real receiver would see it.
    """
    horizons = POSITION_HORIZONS_S
    rng = np.random.default_rng(seed)
    rows: dict[str, list] = {k: [] for k in ["seg", "t", "veh", "hour", "hist", "fut", "graph"]}
    for res in results:
        assert res.scenario.dt_s == 1.0, "position samples assume 1 s steps"
        paths = _path_history(res)
        h0 = _start_hour(res)
        for aid, tr in _tracks(res).items():
            if noise_m > 0:
                tr["xyz"] = add_noise(tr["xyz"], rng, noise_m)
            air = np.isin(tr["status"], list(AIRBORNE | {"background"}))
            starts = np.flatnonzero(air & ~np.r_[False, air[:-1]])
            ends = np.flatnonzero(air & ~np.r_[air[1:], False]) + 1
            for a, b in zip(starts, ends, strict=True):
                for i in range(a + HISTORY_S - 1, b - min(horizons), stride_s):
                    fut = np.full((len(horizons), 3), np.nan)
                    for j, h in enumerate(horizons):
                        if i + h < b:
                            fut[j] = tr["xyz"][i + h]
                    path = _path_at(paths.get(aid, []), float(tr["t"][i]))
                    graph: dict[str, float] = {}
                    if path and len(path) >= 2:
                        graph, _ = graph_context(network, path, float(tr["xyz"][i, 0]), float(tr["xyz"][i, 1]))
                    rows["seg"].append(f"{res.scenario.name}-{res.seed}-{aid}-{a}")
                    rows["t"].append(float(tr["t"][i]))
                    rows["veh"].append("")  # the aircraft class is not a model feature (unknown)
                    rows["hour"].append((h0 + float(tr["t"][i]) / 3600.0) % 24.0)
                    rows["hist"].append(tr["xyz"][i - HISTORY_S + 1 : i + 1])
                    rows["fut"].append(fut)
                    rows["graph"].append(graph)
    n = len(rows["t"])
    samples = PositionSamples(
        day=np.array(["sim"] * n),
        segment_id=np.array(rows["seg"]),
        t=np.array(rows["t"]),
        vehicle=np.array(rows["veh"]),
        hour=np.array(rows["hour"]),
        history=np.stack(rows["hist"]) if n else np.zeros((0, HISTORY_S, 3)),
        future=np.stack(rows["fut"]) if n else np.zeros((0, len(horizons), 3)),
        horizons_s=horizons,
    )
    return samples, rows["graph"]


def _observer(result: SimulationResult, network: Network) -> TrafficObserver:
    """A ``TrafficObserver`` fed with the run's telemetry (what the live service would also have)."""
    start = datetime.fromisoformat(result.scenario.start_time)
    obs = TrafficObserver(network)
    for r in result.telemetry:
        t = (datetime.fromisoformat(r["timestamp"].replace("Z", "+00:00")) - start).total_seconds()
        obs.add(t, r["aircraft_id"], r["lat"], r["lon"], r["alt_m"], r["ground_speed_mps"])
    return obs


def _met_slowdown(res: SimulationResult, network: Network, path: list[str], t0: float, t1: float) -> bool:
    edges = {network.edge_between(a, b).edge_id for a, b in zip(path, path[1:], strict=False)}
    return any(edges & set(sd.edges) and sd.start_s < t1 and t0 < sd.end_s for sd in res.scenario.corridor_slowdowns)


def eta_samples(
    results: list[SimulationResult], network: Network, stride_s: int = 30, departures: bool = True
) -> EtaSamples:
    """ETA samples from every completed, undiverted simulated flight.

    Mid-flight samples (observed speed, every ``stride_s`` s) plus, if ``departures``, one
    departure sample per flight: the query the route engine makes at the departure step
    (no observed speed, cruise assumed), whose target is the actual touchdown time. The
    route engine only ever asks at departure, so a model trained on mid-flight samples
    alone would be optimistic there (it never saw the take-off, climb-out and metering).
    """
    X, y, cv_s, act_s, grp, slowed = [], [], [], [], [], []
    for res in results:
        tracks = _tracks(res)
        observer = _observer(res, network)
        paths = _path_history(res)
        h0 = _start_hour(res)
        dep_by_id = {e["flight_id"]: e for e in res.events if e["kind"] == "departure"}
        active: list[tuple[float, float, str]] = []  # (dep t, arr t, aircraft) for traffic-ahead
        arrivals = [e for e in res.events if e["kind"] == "arrival" and e.get("flight_id") in dep_by_id]
        for arr in arrivals:
            active.append((dep_by_id[arr["flight_id"]]["t"], arr["t"], arr["aircraft_id"]))
        for arr in arrivals:
            if arr.get("diverted"):
                continue
            dep = dep_by_id[arr["flight_id"]]
            aid = arr["aircraft_id"]
            flight_slowed = _met_slowdown(res, network, list(dep["path"]), float(dep["t"]), float(arr["t"]))
            cruise = VEHICLE.cruise_speed_mps
            tr = tracks[aid]
            if departures:
                path0 = list(dep["path"])
                t0 = float(dep["t"])
                traffic0 = 0
                for d_t, a_t, other in active:
                    if other == aid or not (d_t <= t0 < a_t):
                        continue
                    op = _path_at(paths.get(other, []), t0)
                    if op and set(op) & set(path0[1:]):
                        traffic0 += 1
                row, speed0 = eta_query_row(
                    network, path0, (h0 + t0 / 3600.0) % 24.0, float(traffic0), observed=observer.observe(t0)
                )
                cv0 = network.route_length_m(path0) / max(1.0, speed0)
                actual0 = max(1.0, float(arr["t"]) - t0)
                X.append(row)
                y.append(math.log(actual0 / max(1.0, cv0)))
                cv_s.append(cv0)
                act_s.append(actual0)
                grp.append(f"{res.scenario.name}-{res.seed}-{arr['flight_id']}")
                slowed.append(flight_slowed)
            in_flight = (tr["t"] > dep["t"]) & (tr["t"] <= arr["t"])
            at_site = np.flatnonzero(in_flight & np.isin(tr["status"], list(AT_SITE)))
            reach_t = float(tr["t"][at_site[0]]) if len(at_site) else float(arr["t"])
            idx = np.flatnonzero(in_flight & (tr["t"] <= reach_t - stride_s))
            for i in idx[::stride_s]:
                t = float(tr["t"][i])
                path = _path_at(paths.get(aid, []), t)
                if not path or path[-1] != arr["node"]:
                    continue
                graph, nxt = graph_context(network, path, float(tr["xyz"][i, 0]), float(tr["xyz"][i, 1]))
                remaining_nodes = path[nxt:]
                speed = float(tr["speed"][i])
                cv_rem = graph["remaining_route_m"] / cv_speed(cruise, speed)
                traffic = 0
                for d_t, a_t, other in active:
                    if other == aid or not (d_t <= t < a_t):
                        continue
                    op = _path_at(paths.get(other, []), t)
                    if op and set(op) & set(remaining_nodes):
                        traffic += 1
                X.append(
                    eta_row(
                        (h0 + t / 3600.0) % 24.0,
                        graph["remaining_route_m"],
                        cv_rem,
                        speed,
                        cruise,
                        len(remaining_nodes),
                        sum(is_junction(network, n) for n in remaining_nodes[:-1]),
                        float(traffic),
                        obs=observer.observe(t).path_features(
                            network, path[max(nxt - 1, 0) :], first_edge_m=graph["dist_next_node_m"]
                        ),
                    )
                )
                actual = max(1.0, reach_t - t)
                y.append(math.log(actual / max(1.0, cv_rem)))
                cv_s.append(cv_rem)
                act_s.append(actual)
                grp.append(f"{res.scenario.name}-{res.seed}-{arr['flight_id']}")
                slowed.append(flight_slowed)
    return EtaSamples(
        np.array(X, dtype=float).reshape(-1, len(ETA_FEATURES)),
        np.array(y),
        np.array(cv_s),
        np.array(act_s),
        np.array(grp, dtype=str),
        np.array(slowed, dtype=bool),
    )


def departure_mask(X: np.ndarray) -> np.ndarray:
    """True for the departure-query rows of an ETA feature matrix."""
    return X[:, ETA_FEATURES.index("from_rest")] > 0.5
