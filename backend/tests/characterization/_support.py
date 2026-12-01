"""Shared helpers for the characterization tests and for ``_regenerate.py`` (EPIC-01)."""

import json
import os

os.environ.setdefault("OMP_NUM_THREADS", "1")  # torch and LightGBM clash over libomp on macOS (see tests/conftest.py)

import uuid
from pathlib import Path
from typing import Any

from aerolink.network import Network
from aerolink.sim.state import FlightPlan
from aerolink.traffic import TrafficForecast, forecast_traffic, node_capacity

HERE = Path(__file__).parent
GOLDEN = HERE / "golden"
FIXTURES = HERE / "fixtures"
REPO = HERE.parents[2]
NETWORK_FILE = REPO / "airspace" / "central-fl-v1.geojson"
GBM_DIR = REPO / "backend" / "models" / "aerolink-gbm"

# Origin/destination pairs on the committed network with at least 2 candidate routes.
# EPIC-08 A14: the engine no longer offers routes one charge cannot fly, so the old pairs ev-lal>ev-orl (1 option left) and
# ev-sef>ev-suntrax (none) were replaced by pairs that keep two or more options.
PAIRS = [("ev-lal", "ev-water-st"), ("ev-suntrax", "ev-water-st"), ("ev-suntrax", "ev-orl")]


def load_network() -> Network:
    return Network.from_geojson(NETWORK_FILE)


def load_golden(name: str) -> dict:
    return json.loads((GOLDEN / name).read_text())


def load_snapshot() -> tuple[float, list[FlightPlan]]:
    """The planned flights recorded from a deterministic sim run (see ``_regenerate.py``)."""
    data = json.loads((FIXTURES / "planned_flights.json").read_text())
    plans = [
        FlightPlan(
            flight_id=uuid.UUID(f["flight_id"]),
            request_id=uuid.UUID(int=0),
            route_id=uuid.UUID(int=0),
            path=f["path"],
            destination_node=f["destination_node"],
            departure_time=f["departure_time"],
            eta_by_node=f["eta_by_node"],
        )
        for f in data["flights"]
    ]
    return float(data["t_s"]), plans


def capacities(net: Network) -> dict[str, int]:
    return {nid: node_capacity(props) for nid, props in net.nodes.items() if "waypoint" not in props.get("types", [])}


def traffic_levels(forecast: TrafficForecast, t0: float, t1: float) -> dict[str, dict[str, str]]:
    """Per node, the minute-bins in [t0, t1) whose p50 or p90 level is not ``low`` (all others are ``low``)."""
    out: dict[str, dict[str, str]] = {}
    for node in sorted(forecast.bins):
        for minute in range(int(t0 // 60), int(t1 // 60)):
            t = minute * 60.0 + 30.0
            p50, p90 = forecast.level_at(node, t, "p50"), forecast.level_at(node, t, "p90")
            if p50 != "low" or p90 != "low":
                out.setdefault(node, {})[str(minute)] = f"{p50}/{p90}"
    return out


def forecast_for(plans: list[FlightPlan], net: Network) -> TrafficForecast:
    return forecast_traffic(plans, capacities(net))


def shortest_golden(net: Network) -> dict:
    out = {}
    for a, b in PAIRS:
        paths = net.shortest_paths(a, b, k=3)
        out[f"{a}>{b}"] = [{"path": p, "length_m": round(net.route_length_m(p), 1)} for p in paths]
    return out


def ai_ranking(
    net: Network, plans: list[FlightPlan], t_s: float, origin: str, destination: str, mu_risk_s: float | None = 0.0
) -> list[dict]:
    """The AI engine's ranked options (aerolink-gbm ETAs) for one request.

    ``mu_risk_s=0.0`` (default): the pinned numbers rank on time and waits only (the old A2 config left the risk term
    off). ``mu_risk_s=None``: the shipped default (``AeroLinkConfig()``, lambda = 600 s),
    the production ranking (EPIC-08 A11).
    The default-lambda rows also carry ``risk`` (P), so the golden shows how big the penalty term was.
    """
    from aerolink.forecast.gbm import GBMForecaster
    from aerolink.routing.aerolink import AeroLinkAdvisor, AeroLinkConfig

    cfg = AeroLinkConfig() if mu_risk_s is None else AeroLinkConfig(mu_risk_s=mu_risk_s)
    advisor = AeroLinkAdvisor(net, GBMForecaster.load(net, GBM_DIR), cfg)
    options = advisor.request_routes(origin, destination, t_s, planned=plans)
    rows: list[dict[str, Any]] = [
        {"path": o.path, "total_s": round(o.total_predicted_s), "eta_s": round(o.eta_s)} for o in options
    ]
    if mu_risk_s is None:
        for row, o in zip(rows, options, strict=True):
            row["risk"] = round(o.bunching_risk, 4)
    return rows


GBM_INPUTS = [
    # (origin, destination, origin_t_s, local_hour, traffic_ahead, current_speed_mps)
    ("ev-lal", "ev-orl", 0.0, 8.0, 0.0, None),
    ("ev-lal", "ev-orl", 600.0, 17.5, 3.0, None),
    ("ev-suntrax", "ev-water-st", 300.0, 12.0, 1.0, None),
    ("ev-sef", "ev-suntrax", 0.0, 6.0, 5.0, None),
    ("ev-orl", "ev-lal", 900.0, 8.0, 2.0, 40.0),
]


def gbm_predictions(net: Network) -> list[dict]:
    from aerolink.forecast.gbm import GBMForecaster

    f = GBMForecaster.load(net, GBM_DIR)
    out = []
    for origin, dest, t0, hour, ahead, speed in GBM_INPUTS:
        path = net.shortest_paths(origin, dest, k=1)[0]
        f.local_hour, f.traffic_ahead = hour, ahead
        last = f.predict_eta(path, t0, current_speed_mps=speed).etas[-1]
        out.append(
            {
                "input": [origin, dest, t0, hour, ahead, speed],
                "eta_p10": round(last.eta_p10 - t0, 1),
                "eta_p50": round(last.eta_p50 - t0, 1),
                "eta_p90": round(last.eta_p90 - t0, 1),
            }
        )
    return out
