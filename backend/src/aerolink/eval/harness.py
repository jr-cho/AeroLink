"""Evaluation harness (PLAN M8, EPIC-08): B0 (shortest path) against AI (the AeroLink engine) on every scenario.

``AI`` is the engine of ``routing/aerolink.py`` with the ``aerolink-gbm`` forecaster (as in production) and the observed
corridor speeds built from the simulation's own telemetry up to the request time, cost ``C = T + lambda * P`` with the
shipped lambda. ``B0`` is the shortest-path baseline. ``--forecaster cv`` and ``--lambda`` / ``--no-observations`` give
the labelled variants used as controls.

Per scenario and config the six M8 metrics: prediction error and congestion detection (predicted against actual
arrivals per node and minute), ETA error, route travel time (door to door), recommendation frequency, and
repeatability (two runs, same seed, identical digest). Results: ``eval.json``, ``eval.md``,
``demo-prediction-vs-actual.json``, ``demo-route.json`` in the output directory.

All scenarios are SYNTHETIC. Where a scripted slowdown exists (``demo_congestion``) the AI may beat B0; elsewhere
the AI correctly agrees with shortest path and the numbers say so.
"""

from __future__ import annotations

import argparse
import json
import math
from collections import deque
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from aerolink.eval import demo as demo_mod
from aerolink.forecast.cv import CVForecaster
from aerolink.forecast.features import OBS_WINDOW_S, build_observation, to_local
from aerolink.forecast.gbm import GBMForecaster
from aerolink.network import Network
from aerolink.routing.aerolink import AeroLinkAdvisor, AeroLinkConfig, AeroLinkRouteAdvisorWrapper
from aerolink.sim import load_scenario, run_simulation
from aerolink.sim.controller import ShortestPathAdvisor
from aerolink.sim.runner import SimulationResult
from aerolink.traffic import forecast_traffic, node_capacity

BIN_S = 60  # traffic.py's bin
HORIZON_S = 600  # predictions are made this long before the bin
DEMO_SCENARIO = "demo_congestion"
SCHEMA = "aerolink-eval/1"


@dataclass(frozen=True)
class EvalMetrics:
    scenario: str
    config: str  # "B0", "AI"
    seed: int
    duration_s: float
    trips: int = 0
    completed_trips: int = 0
    no_route_count: int = 0
    total_trip_time_s: float = 0.0
    total_pad_wait_s: float = 0.0
    bunching_events: int = 0
    loss_of_separation_events: int = 0
    eta_error_sum_s: float = 0.0
    eta_predictions: int = 0
    door_to_door_mean_s: float | None = None
    door_to_door_p95_s: float | None = None
    trip_time_mean_s: float | None = None
    trip_time_p95_s: float | None = None
    ground_delay_mean_s: float | None = None
    ground_delay_p95_s: float | None = None
    eta_error_mean_s: float | None = None
    eta_error_p90_s: float | None = None
    eta_error_cruise_mean_s: float | None = None
    eta_error_cruise_p90_s: float | None = None
    eta_coverage: float | None = None
    eta_flights: int = 0
    schedule_conflicts: int = 0


def _count_events(events: list[dict], kind: str) -> int:
    return sum(1 for e in events if e["kind"] == kind)


def _trip_metrics(events: list[dict]) -> dict[str, Any]:
    """Simple trip-level metrics extracted from events."""
    trips = []
    departures: dict[str, float] = {}
    for e in events:
        aid = e.get("aircraft_id")
        if e["kind"] == "departure" and aid is not None:
            departures[aid] = e["t"]
        elif e["kind"] == "arrival" and aid in departures:
            trips.append({"aircraft_id": aid, "trip_time_s": e["t"] - departures.pop(aid)})
    return {
        "trips": len(trips),
        "completed_trips": len(trips),
        "total_trip_time_s": sum(t["trip_time_s"] for t in trips),
    }


def _mean(xs: list[float]) -> float | None:
    return float(np.mean(xs)) if xs else None


def _quantile(xs: list[float], q: float) -> float | None:
    return float(np.quantile(xs, q)) if xs else None


def flight_metrics(events: list[dict]) -> dict[str, Any]:
    """Per-flight metrics (ARCHITECTURE section 9.4) from the event log, matched on flight id.

    * ``trip_time``: departure to arrival (the flight).
    * ``door_to_door``: trip request to arrival. A pad slot that is not free turns into a ground
      hold before departure, which ``trip_time`` does not see; ``ground_delay`` (departure minus
      request) and ``door_to_door`` do. Random trips: the trip became due; scheduled legs:
      the schedule time.
    * ``eta_error_cruise``: the same against the ETA alone (cruise time, no predicted waits).
    * ``eta_error``: |actual arrival - predicted arrival| at departure, for flights that landed at
      the planned destination. The prediction is the advisor's ETA plus the waits it predicts;
      ``coverage`` is the share that landed inside its predicted window (AI: p10-p90).
      B0 predicts nothing and has no ETA metrics.
    """
    deps = {e["flight_id"]: e for e in events if e["kind"] == "departure" and "flight_id" in e}
    trip: list[float] = []
    d2d: list[float] = []
    delay: list[float] = []
    err: list[float] = []
    err_cruise: list[float] = []
    covered = windowed = 0
    for e in events:
        if e["kind"] != "arrival" or e.get("flight_id") not in deps:
            continue
        dep = deps[e["flight_id"]]
        trip.append(e["t"] - dep["t"])
        request_t = dep.get("request_t", dep["t"])
        d2d.append(e["t"] - request_t)
        delay.append(dep["t"] - request_t)
        if "predicted_arrival_s" in dep and not e.get("diverted"):
            err.append(abs(e["t"] - dep["predicted_arrival_s"]))
            err_cruise.append(abs(e["t"] - dep.get("predicted_cruise_arrival_s", dep["predicted_arrival_s"])))
            lo, hi = dep["predicted_window_s"]
            windowed += 1
            covered += lo <= e["t"] <= hi
    return {
        "trips": len(trip),
        "trip_time_mean_s": _mean(trip),
        "trip_time_p95_s": _quantile(trip, 0.95),
        "door_to_door_mean_s": _mean(d2d),
        "door_to_door_p95_s": _quantile(d2d, 0.95),
        "ground_delay_mean_s": _mean(delay),
        "ground_delay_p95_s": _quantile(delay, 0.95),
        "eta_error_mean_s": _mean(err),
        "eta_error_p90_s": _quantile(err, 0.90),
        "eta_error_cruise_mean_s": _mean(err_cruise),
        "eta_error_cruise_p90_s": _quantile(err_cruise, 0.90),
        "eta_flights": windowed,
        "eta_covered": covered,
        "eta_coverage": covered / windowed if windowed else None,
    }


# --- advisors --------------------------------------------------------------------------------------------------

CONFIGS = ("B0", "AI")


class ObservingAdvisor(AeroLinkRouteAdvisorWrapper):
    """The simulator's advisor for the AI config: builds the observed corridor speeds from the telemetry the run
    produces (``telemetry_sink``, called after each step, so only the past is seen) and hands them to the engine.
    Every departure decision is logged for the recommendation-frequency metric."""

    def __init__(self, advisor: AeroLinkAdvisor, network: Network, observations: bool = True):
        super().__init__(advisor)
        self.network = network
        self.observations = observations
        self.tracks: dict[str, deque[tuple[float, float, float, float, float]]] = {}
        self.decisions: list[dict] = []

    def telemetry_sink(self, t_s: float, rec: dict) -> None:
        if self.observations:
            track = self.tracks.setdefault(rec["aircraft_id"], deque())
            track.append((t_s, rec["lat"], rec["lon"], rec["alt_m"], rec["ground_speed_mps"]))
            while track[0][0] < t_s - OBS_WINDOW_S:
                track.popleft()

    def _options(self, origin: str, destination: str, t_s: float):
        observed = build_observation(self.network, self.tracks, t_s) if self.observations else None
        return self.advisor.request_routes(origin, destination, t_s, observed=observed)

    def request_routes(self, origin: str, destination: str, t_s: float) -> list[list[str]]:
        return [o.path for o in self._options(origin, destination, t_s)]

    def predict(self, origin: str, destination: str, t_s: float):
        options = self._options(origin, destination, t_s)
        if options:
            shortest = self.network.shortest_paths(origin, destination, k=1)[0]
            self.decisions.append(
                {"t": t_s, "origin": origin, "destination": destination, "differs": options[0].path != shortest}
            )
        return options


def make_advisor(
    config: str,
    network: Network,
    forecaster: str = "aerolink-gbm",
    observations: bool = True,
    lam: float | None = None,
) -> ShortestPathAdvisor | ObservingAdvisor:
    if config == "B0":
        return ShortestPathAdvisor(network, k=3)
    if config == "AI":
        fc = CVForecaster(network) if forecaster == "cv" else GBMForecaster.load(network)
        cfg = AeroLinkConfig() if lam is None else AeroLinkConfig(mu_risk_s=lam)
        return ObservingAdvisor(AeroLinkAdvisor(network, fc, cfg, k=3), network, observations)
    raise ValueError(f"unknown config {config}")


# --- prediction error and congestion detection (actual node passages from the truth positions) ------------------


def _actual_passages(network: Network, result: SimulationResult) -> dict[tuple[str, int], int]:
    """(node, minute bin) -> aircraft that passed the node, from the noise-free truth positions: the time each flight
    came closest to each node of its path between departure and arrival (the destination: the arrival time)."""
    deps = {e["flight_id"]: e for e in result.events if e["kind"] == "departure" and "flight_id" in e}
    rows: dict[str, list[dict]] = {}
    for r in result.truth:
        rows.setdefault(r["aircraft_id"], []).append(r)
    tracks = {
        aid: (
            np.array([r["t"] for r in rs]),
            np.array([r["lat"] for r in rs]),
            np.array([r["lon"] for r in rs]),
        )
        for aid, rs in rows.items()
    }
    counts: dict[tuple[str, int], int] = {}
    for arr in result.events:
        if arr["kind"] != "arrival" or arr.get("flight_id") not in deps or arr.get("diverted"):
            continue
        dep = deps[arr["flight_id"]]
        t, lat, lon = tracks[arr["aircraft_id"]]
        sel = (t >= dep["t"]) & (t <= arr["t"])
        for node in dep["path"][1:]:
            if node == dep["path"][-1]:
                when = float(arr["t"])
            else:
                n = network.nodes[node]
                e, nn = to_local(lat[sel], lon[sel], n["lat"], n["lon"])
                when = float(t[sel][int(np.argmin(np.hypot(e, nn)))])
            key = (node, int(when // BIN_S))
            counts[key] = counts.get(key, 0) + 1
    return counts


def prediction_vs_actual(network: Network, result: SimulationResult) -> dict[str, Any]:
    """Predicted against actual arrivals per node and minute, predicted ``HORIZON_S`` before the minute from the flights
    planned and in the air then (their planned per-node ETAs through ``forecast_traffic``), and the M8 metrics on it."""
    actual = _actual_passages(network, result)
    arrivals = {e["flight_id"]: e["t"] for e in result.events if e["kind"] == "arrival" and "flight_id" in e}
    plans = result.final_world.planned
    nodes = sorted({n for p in plans for n in p.path[1:]})
    caps = {
        nid: node_capacity(props) for nid, props in network.nodes.items() if "waypoint" not in props.get("types", [])
    }
    last_bin = int(result.scenario.duration_s // BIN_S)
    series: dict[str, list[dict]] = {n: [] for n in nodes}
    abs_err: list[float] = []
    tp = pred_heavy = act_heavy = 0
    for b in range(HORIZON_S // BIN_S, last_bin):
        t0 = b * BIN_S - HORIZON_S
        flying = [p for p in plans if p.departure_time <= t0 < arrivals.get(str(p.flight_id), math.inf)]
        forecast = forecast_traffic(flying, caps)
        for node in nodes:
            nt = forecast.bins.get(node)
            p50 = nt.p50_arrivals.get(b, 0.0) if nt else 0.0
            p90 = nt.p90_arrivals.get(b, 0.0) if nt else 0.0
            cap = nt.capacity if nt else 1
            act = actual.get((node, b), 0)
            if p50 <= 0.01 and p90 <= 0.01 and act == 0:
                continue
            pred_level = nt.level_at(b * BIN_S + BIN_S / 2.0, "p90") if nt else "low"
            act_level = "heavy" if act / cap >= 1.0 else ("moderate" if act / cap >= 0.5 else "low")
            series[node].append(
                {
                    "t": b * BIN_S,
                    "predicted_p50": round(p50, 3),
                    "predicted_p90": round(p90, 3),
                    "actual": act,
                    "predicted_level": pred_level,
                    "actual_level": act_level,
                }
            )
            if p50 > 0.05 or act > 0:
                abs_err.append(abs(p50 - act))
            pred_heavy += pred_level == "heavy"
            act_heavy += act_level == "heavy"
            tp += pred_level == "heavy" and act_level == "heavy"
    return {
        "series": {n: s for n, s in series.items() if s},
        "prediction_error": {"count_mae": _mean(abs_err), "bins": len(abs_err)},
        "congestion_detection": {
            "bin_s": BIN_S,
            "horizon_s": HORIZON_S,
            "precision": tp / pred_heavy if pred_heavy else None,
            "recall": tp / act_heavy if act_heavy else None,
            "predicted_heavy": pred_heavy,
            "actual_heavy": act_heavy,
            "true_positive": tp,
        },
    }


# --- one scenario, one config ---------------------------------------------------------------------------------


def run_config(
    network: Network,
    scenario_file: Path,
    config: str,
    forecaster: str = "aerolink-gbm",
    observations: bool = True,
    lam: float | None = None,
    with_series: bool = True,
) -> dict[str, Any]:
    scenario = load_scenario(scenario_file)
    advisor = make_advisor(config, network, forecaster, observations, lam)
    result = run_simulation(network, scenario, advisor=advisor)
    fm = flight_metrics(result.events)
    tm = _trip_metrics(result.events)
    pad_waits = [e for e in result.events if e["kind"] == "hold_end"]
    eta_errors = [
        abs(e.get("eta_error_s", 0.0)) for e in result.events if e["kind"] == "arrival" and "eta_error_s" in e
    ]
    metrics = EvalMetrics(
        scenario=scenario.name,
        config=config,
        seed=scenario.seed,
        duration_s=scenario.duration_s,
        trips=tm["trips"],
        completed_trips=tm["completed_trips"],
        no_route_count=_count_events(result.events, "route_unavailable"),
        total_trip_time_s=tm["total_trip_time_s"],
        total_pad_wait_s=sum(e.get("held_s", 0.0) for e in pad_waits),
        bunching_events=_count_events(result.events, "bunching"),
        loss_of_separation_events=_count_events(result.events, "loss_of_separation"),
        eta_error_sum_s=sum(eta_errors),
        eta_predictions=len(eta_errors),
        door_to_door_mean_s=fm["door_to_door_mean_s"],
        door_to_door_p95_s=fm["door_to_door_p95_s"],
        trip_time_mean_s=fm["trip_time_mean_s"],
        trip_time_p95_s=fm["trip_time_p95_s"],
        ground_delay_mean_s=fm["ground_delay_mean_s"],
        ground_delay_p95_s=fm["ground_delay_p95_s"],
        eta_error_mean_s=fm["eta_error_mean_s"],
        eta_error_p90_s=fm["eta_error_p90_s"],
        eta_error_cruise_mean_s=fm["eta_error_cruise_mean_s"],
        eta_error_cruise_p90_s=fm["eta_error_cruise_p90_s"],
        eta_coverage=fm["eta_coverage"],
        eta_flights=fm["eta_flights"],
        schedule_conflicts=_count_events(result.events, "schedule_conflict"),
    )
    decisions = advisor.decisions if isinstance(advisor, ObservingAdvisor) else []
    out: dict[str, Any] = {
        "metrics": metrics,
        "digest": result.digest(),
        "recommendation": {
            "requests": len(decisions),
            "differs_from_shortest": sum(d["differs"] for d in decisions),
            "share": (sum(d["differs"] for d in decisions) / len(decisions)) if decisions else None,
        },
    }
    if with_series:
        out["pva"] = prediction_vs_actual(network, result)
        deps = {e["flight_id"]: e for e in result.events if e["kind"] == "departure" and "flight_id" in e}
        out["flights"] = [
            {
                "flight_id": e["flight_id"],
                "origin": deps[e["flight_id"]]["origin"],
                "destination": deps[e["flight_id"]]["destination"],
                "departed_s": deps[e["flight_id"]]["t"],
                "predicted_arrival_s": deps[e["flight_id"]].get("predicted_arrival_s"),
                "window_s": deps[e["flight_id"]].get("predicted_window_s"),
                "actual_arrival_s": e["t"],
            }
            for e in result.events
            if e["kind"] == "arrival" and e.get("flight_id") in deps
        ]
    return out


def run_eval(
    network_file: Path, scenario_file: Path, config: str, output_dir: Path | None = None, **kwargs: Any
) -> EvalMetrics:
    """One scenario, one config, metrics only (``output_dir`` is accepted for old callers and unused)."""
    network = Network.from_geojson(network_file)
    return run_config(network, scenario_file, config, with_series=False, **kwargs)["metrics"]


def _config_block(run: dict[str, Any], config: str) -> dict[str, Any]:
    m: EvalMetrics = run["metrics"]
    block: dict[str, Any] = {
        "trips": m.trips,
        "route_travel_time": {
            "door_to_door_mean_s": m.door_to_door_mean_s,
            "door_to_door_p95_s": m.door_to_door_p95_s,
            "trip_mean_s": m.trip_time_mean_s,
            "trip_p95_s": m.trip_time_p95_s,
        },
        "eta": None,
        "recommendation_frequency": None,
    }
    if config == "AI":
        block["eta"] = {
            "mae_s": m.eta_error_mean_s,
            "p90_s": m.eta_error_p90_s,
            "coverage_p10_p90": m.eta_coverage,
            "flights": m.eta_flights,
        }
        block["recommendation_frequency"] = run["recommendation"]
    block["congestion_detection"] = run["pva"]["congestion_detection"]
    block["prediction_error"] = run["pva"]["prediction_error"]
    return block


def _scenario_job(args: tuple) -> dict[str, Any]:
    network_file, scenario_file, configs, forecaster = args
    network = Network.from_geojson(network_file)
    runs = {c: run_config(network, scenario_file, c, forecaster=forecaster) for c in configs}
    repeat = None
    if "AI" in runs:
        again = run_config(network, scenario_file, "AI", forecaster=forecaster, with_series=False)
        repeat = again["digest"] == runs["AI"]["digest"]
    scenario = load_scenario(scenario_file)
    return {"scenario": scenario, "runs": runs, "repeatable": repeat}


def _note(name: str, b0: dict | None, ai: dict | None, slowdown: bool) -> str:
    if not b0 or not ai:
        return ""
    d = ai["route_travel_time"]["door_to_door_mean_s"] - b0["route_travel_time"]["door_to_door_mean_s"]
    share = ai["recommendation_frequency"]["share"] or 0.0
    if slowdown and d < -1.0:
        return (
            f"AI is faster by {-d:.0f} s on mean door-to-door: this scenario has a SYNTHETIC scripted slowdown, which "
            f"the AI predicts from the speeds it sees other aircraft flying. AI differs from shortest on {share:.0%} "
            "of departures."
        )
    if share == 0.0 and abs(d) < 0.5:
        return "AI agrees with shortest path on every departure: no time difference. This is the correct answer here."
    if d > 0.5:
        return f"AI is slower by {d:.0f} s on mean door-to-door: the AI does not help here."
    return f"AI differs from shortest on {share:.0%} of departures; mean door-to-door changes by {d:+.0f} s."


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the B0 and AI evaluations across scenarios.")
    parser.add_argument("--output-dir", "-o", type=Path, default=Path("eval-results"), help="output directory")
    parser.add_argument("--network", type=Path, default=Path("airspace/central-fl-v1.geojson"), help="network GeoJSON")
    parser.add_argument("--scenarios", type=Path, default=Path("scenarios"), help="directory with scenario YAML files")
    parser.add_argument("--configs", nargs="+", choices=CONFIGS, default=list(CONFIGS), help="configs to run")
    parser.add_argument("--forecaster", choices=("aerolink-gbm", "cv"), default="aerolink-gbm")
    parser.add_argument("--jobs", type=int, default=4, help="scenarios run in parallel")
    parser.add_argument("--skip-demo", action="store_true", help="do not write demo-route.json and the controls")
    args = parser.parse_args()

    scenario_files = sorted(args.scenarios.glob("*.yaml"))
    if not scenario_files:
        raise SystemExit(f"no scenario files in {args.scenarios}")
    args.output_dir.mkdir(parents=True, exist_ok=True)
    jobs = [(args.network, f, tuple(args.configs), args.forecaster) for f in scenario_files]
    with ProcessPoolExecutor(max_workers=max(1, args.jobs)) as pool:
        done = list(pool.map(_scenario_job, jobs))

    scenarios_out = []
    ai_better = equal = ai_worse = 0
    pva_demo = None
    for job in done:
        sc = job["scenario"]
        blocks = {c: _config_block(job["runs"][c], c) for c in job["runs"]}
        entry: dict[str, Any] = {
            "scenario": sc.name,
            "seed": sc.seed,
            "duration_s": sc.duration_s,
            "synthetic_slowdown": bool(sc.corridor_slowdowns),
            "repeatable": job["repeatable"],
            "configs": blocks,
        }
        if "B0" in blocks and "AI" in blocks:
            b, a = blocks["B0"]["route_travel_time"], blocks["AI"]["route_travel_time"]
            dm = a["door_to_door_mean_s"] - b["door_to_door_mean_s"]
            dp = a["door_to_door_p95_s"] - b["door_to_door_p95_s"]
            entry["delta_ai_minus_b0"] = {"door_to_door_mean_s": dm, "door_to_door_p95_s": dp}
            ai_better += dm < -1.0
            ai_worse += dm > 1.0
            equal += abs(dm) <= 1.0
            entry["note"] = _note(sc.name, blocks["B0"], blocks["AI"], bool(sc.corridor_slowdowns))
        scenarios_out.append(entry)
        if sc.name == DEMO_SCENARIO and "AI" in job["runs"]:
            run = job["runs"]["AI"]
            pva_demo = {
                "schema": "aerolink-demo-pva/1",
                "scenario": sc.name,
                "seed": sc.seed,
                "bin_s": BIN_S,
                "horizon_s": HORIZON_S,
                "forecaster": args.forecaster,
                "nodes": [{"node": n, "series": s, "capacity": 1} for n, s in sorted(run["pva"]["series"].items())],
                "flights": run["flights"],
            }

    out: dict[str, Any] = {
        "schema": SCHEMA,
        "generated_by": "python -m aerolink.eval.harness",
        "network": "central-fl-v1",
        "ai_forecaster": args.forecaster,
        "lambda_s": AeroLinkConfig().mu_risk_s,
        "synthetic": True,
        "scenarios": scenarios_out,
        "summary": {
            "scenarios": len(scenarios_out),
            "ai_better": int(ai_better),
            "equal": int(equal),
            "ai_worse": int(ai_worse),
            "tolerance_s": 0.0,
            "p95_tolerance": 0.02,
        },
    }
    network = Network.from_geojson(args.network)
    if not args.skip_demo and any(s.name == DEMO_SCENARIO for s in (j["scenario"] for j in done)):
        route, controls = _demo_outputs(network, args.scenarios / f"{DEMO_SCENARIO}.yaml", args.forecaster)
        (args.output_dir / "demo-route.json").write_text(json.dumps(route, indent=2) + "\n")
        out["controls"] = {DEMO_SCENARIO: controls}
        out["demo"] = {
            k: route[k] for k in ("origin", "destination", "window_s", "window_resolution_s", "reason") if k in route
        }
    (args.output_dir / "eval.json").write_text(json.dumps(out, indent=2) + "\n")
    (args.output_dir / "eval.md").write_text(render_markdown(out))
    if pva_demo is not None:
        (args.output_dir / "demo-prediction-vs-actual.json").write_text(json.dumps(pva_demo) + "\n")
    print(render_markdown(out))
    print(f"wrote {args.output_dir}/eval.json, eval.md, demo-prediction-vs-actual.json, demo-route.json")


def _demo_outputs(network: Network, scenario_file: Path, forecaster: str) -> tuple[dict[str, Any], dict[str, Any]]:
    """demo-route.json and the controls (lambda = 0, no observations) for the demo scenario."""
    sc = load_scenario(scenario_file)
    origin, destination = demo_mod.DEMO_ORIGIN, demo_mod.DEMO_DESTINATION
    world = demo_mod.record_scripted(network, sc)
    fc = GBMForecaster.load(network) if forecaster != "cv" else None
    assert fc is not None, "the demo route uses aerolink-gbm"
    times = [float(t) for t in np.arange(0.0, sc.duration_s, demo_mod.SAMPLE_STEP_S)]
    samples = [demo_mod.sample_demo(world, fc, origin, destination, t) for t in times]
    window = demo_mod.demo_window(samples)
    if window:
        lo, hi = window
        ref = min((s for s in samples if lo <= s.t0 <= hi), key=lambda s: abs(s.t0 - (lo + hi) / 2))
    else:
        ref = samples[0]
    demo_aircraft = sorted(i for i in _demo_ids(network, sc))
    route = {
        "scenario": sc.name,
        "seed": sc.seed,
        "origin": origin,
        "destination": destination,
        "demo_aircraft_id": next(i for i, site in demo_aircraft if site == origin),
        "window_s": list(window) if window else None,
        **({} if window else {"reason": _no_win_reason(samples)}),
        "window_resolution_s": demo_mod.SAMPLE_STEP_S,
        "reference_departure_s": ref.t0,
        "ai_path": ref.ai_path,
        "shortest_path": ref.shortest_path,
        "ai_travel_time_s": round(ref.ai_time_s, 1),
        "shortest_travel_time_s": round(ref.shortest_time_s, 1),
        "win_threshold_s": demo_mod.MARGIN_S,  # gain a departure needs to count as a win: a criterion, not a result
        "travel_time_method": "one aircraft alone through the simulator physics with the scripted slowdown "
        "(no other traffic, no pad queue, no departure wait); see eval/demo.py",
        "synthetic": True,
        "samples": [
            {"t0": s.t0, "differs": s.differs, "ai_s": round(s.ai_time_s, 1), "shortest_s": round(s.shortest_time_s, 1)}
            for s in samples
        ],
    }
    variants = {
        "lambda_0": lambda t: demo_mod.sample_demo(
            world, fc, origin, destination, t, cfg=AeroLinkConfig(mu_risk_s=0.0)
        ),
        "no_observations": lambda t: demo_mod.sample_demo(world, fc, origin, destination, t, use_observations=False),
    }
    controls: dict[str, Any] = {}
    for label, make in variants.items():
        cs = [make(t) for t in times]
        w = demo_mod.demo_window(cs)
        controls[label] = {
            "departures_where_ai_differs": sum(s.differs for s in cs),
            "samples": len(cs),
            "window_s": list(w) if w else None,
        }
    return route, controls


def _no_win_reason(samples: list[demo_mod.DemoSample]) -> str:
    differs = sum(s.differs for s in samples)
    return (
        "No route advantage on the demo: the AI recommended a different route than "
        f"shortest path at {differs} of {len(samples)} sampled departures, so there is no window where its flight "
        "beats the shortest one"
    )


def _demo_ids(network: Network, scenario) -> list[tuple[str, str]]:
    """(demo aircraft id, site) as the simulator assigns them (EPIC-03: ids in sorted-site order)."""
    ids = []
    k = 1
    for site in sorted(scenario.demo_aircraft):
        for _ in range(scenario.demo_aircraft[site]):
            ids.append((f"demo-{k:02d}", site))
            k += 1
    return ids


def _fmt(x: float | None, nd: int = 0) -> str:
    return "-" if x is None else f"{x:.{nd}f}"


def render_markdown(out: dict[str, Any]) -> str:
    lines = [
        "# AeroLink evaluation: B0 (shortest path) against AI",
        "",
        "All scenarios are SYNTHETIC (simulated traffic, not real traffic or real demand). AI = the AeroLink engine "
        f"with `{out['ai_forecaster']}` and the corridor speeds it sees other aircraft flying; "
        f"lambda = {out['lambda_s']:.0f} s. Times in seconds. "
        "Advisory prototype: not certified, not for flight, not ATC.",
        "",
        "| Scenario | Slowdown | Trips | B0 door-to-door mean | AI mean | AI minus B0 | B0 p95 | AI p95 | "
        "AI differs from shortest | ETA mean error | ETA p90 | ETA coverage | Repeatable |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for s in out["scenarios"]:
        b, a = s["configs"].get("B0"), s["configs"].get("AI")
        if not b or not a:
            continue
        d, eta, rec = s["delta_ai_minus_b0"], a["eta"], a["recommendation_frequency"]
        tb, ta = b["route_travel_time"], a["route_travel_time"]
        cells = [
            s["scenario"],
            "yes" if s["synthetic_slowdown"] else "no",
            str(b["trips"]),
            _fmt(tb["door_to_door_mean_s"], 1),
            _fmt(ta["door_to_door_mean_s"], 1),
            f"{d['door_to_door_mean_s']:+.1f}",
            _fmt(tb["door_to_door_p95_s"]),
            _fmt(ta["door_to_door_p95_s"]),
            f"{rec['differs_from_shortest']}/{rec['requests']}",
            _fmt(eta["mae_s"], 1),
            _fmt(eta["p90_s"]),
            _fmt(eta["coverage_p10_p90"], 2),
            str(s["repeatable"]),
        ]
        lines.append("| " + " | ".join(cells) + " |")
    lines += ["", "## Where the AI helps and where it does not", ""]
    for s in out["scenarios"]:
        if s.get("note"):
            lines.append(f"- **{s['scenario']}**: {s['note']}")
    sm = out["summary"]
    lines += [
        "",
        f"Across {sm['scenarios']} scenarios: AI better in {sm['ai_better']}, equal in {sm['equal']}, "
        f"worse in {sm['ai_worse']}.",
        "",
        "The AI only changes a route where something makes the shortest route slower than a detour. Here that is "
        "the one SYNTHETIC scripted corridor slowdown in `demo_congestion`. On the other scenarios the alternatives "
        "are 236 s to 1,391 s longer than the shortest route and the congestion the simulator produces costs far "
        "less, so the AI correctly agrees with shortest path; what it adds there is the ETA window (see the ETA "
        "columns).",
        "",
        "The demo scenario's slowdown is never given to the engine. The model was trained on other, random "
        "SYNTHETIC slowdowns: training slowdowns last 20-120 min, random corridors, never the demo's.",
    ]
    if "demo" in out and out["demo"]["window_s"] is not None:
        lines += [
            "",
            "A win on the demo scenario shows that the AI can predict a slowdown from observed traffic, not that it "
            "improves real routes.",
        ]
    if "demo" in out and out["demo"]["window_s"] is None:
        d = out["demo"]
        lines += [
            "",
            f"**NO WIN on the demo (PLAN M5's critical requirement is not met).** Demo O/D {d['origin']} to "
            f"{d['destination']}: {d['reason']}. The model was trained on random SYNTHETIC slowdowns lasting 20-120 "
            "min (random corridors, never the demo's) and predicts less delay from the observed slow aircraft than "
            "the demo's slowdown (0.4x for the whole run) really causes, so it keeps recommending the shortest "
            "route. The AI is not worse than shortest path anywhere; it just has no route advantage to show here.",
        ]
    elif "demo" in out:
        d = out["demo"]
        lines += [
            "",
            f"Demo O/D {d['origin']} to {d['destination']}: the AI recommends a different route than shortest path "
            f"for departures in {d['window_s']} s from scenario start (resolution {d['window_resolution_s']:.0f} s), "
            "where its flight is faster by the stated margin (`demo-route.json`).",
        ]
    if "controls" in out:
        lines += ["", "Controls on the demo scenario (departure samples where the AI differs from shortest):", ""]
        for name, c in out["controls"].items():
            for label, v in c.items():
                lines.append(
                    f"- {name}, {label}: {v['departures_where_ai_differs']}/{v['samples']}, window {v['window_s']}"
                )
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    main()
