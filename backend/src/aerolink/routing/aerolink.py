"""The AeroLink route engine: the one AI engine (PLAN-Simplify D3, D12).

Pure calculation layer, no database or network, and deterministic: the same inputs give the same ranked options.
For a request it takes the k most distinct shortest corridor paths, asks the forecaster for ETA windows on each, and
ranks them by the predicted total time

    C = T + lambda * P     (T: cruise time + predicted pad and junction waits, P: bunching risk, lambda: ``mu_risk_s``)

scored against the flights already planned. It only predicts and ranks; it never approves, assigns or holds
anything. The simulator binds it to its world (``bind``) so every request sees the planned flights; the service
passes them explicitly.

This is one class with no feature switches and no en-route suggestions. It predicts pad and junction waits from the
traffic forecast (see ``_predict_pad_wait``). The baseline it is compared with is
``sim.controller.ShortestPathAdvisor``.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from aerolink.forecast.features import TrafficObservation
from aerolink.forecast.gbm import GBMForecaster
from aerolink.forecast.interface import EtaPrediction, Forecaster
from aerolink.network import Network
from aerolink.sim.energy import trip_energy_estimate
from aerolink.sim.world_config import EnergyConfig
from aerolink.traffic import TrafficForecast, forecast_traffic, node_capacity

if TYPE_CHECKING:
    from aerolink.sim.state import FlightPlan, WorldState

# Candidate paths must be at least this diverse (share at most 70% edges).
_MIN_PATH_DIVERSITY = 0.70

# Junction service time: one aircraft per 60 s per junction.
_JUNCTION_SERVICE_S = 60.0

# Default cost trade-off: 600 s per unit of bunching risk.
_MU_RISK_S = 600.0


@dataclass(frozen=True)
class RouteOption:
    path: list[str]
    eta_s: float  # p50 arrival at destination
    eta_window_s: tuple[float, float]  # p10/p90 at destination
    predicted_pad_wait_s: float
    predicted_junction_wait_s: float
    total_predicted_s: float
    bunching_risk: float
    traffic: str  # low / moderate / heavy at destination
    cost_terms: dict[str, float]
    reason: str


@dataclass(frozen=True)
class AeroLinkConfig:
    mu_risk_s: float = _MU_RISK_S  # lambda: seconds of cost per unit of bunching risk (0 ranks on time and waits only)
    min_path_diversity: float = _MIN_PATH_DIVERSITY
    junction_service_s: float = _JUNCTION_SERVICE_S
    energy: EnergyConfig = EnergyConfig()  # the simulator's energy model: which routes one full charge can fly


def _path_diversity(path_a: list[str], path_b: list[str]) -> float:
    """Fraction of edges shared by two paths."""
    edges_a = {(path_a[i], path_a[i + 1]) for i in range(len(path_a) - 1)}
    edges_b = {(path_b[i], path_b[i + 1]) for i in range(len(path_b) - 1)}
    if not edges_a or not edges_b:
        return 0.0
    return len(edges_a & edges_b) / min(len(edges_a), len(edges_b))


def clamp_time(t_s: float, now_s: float, horizon_s: float | None) -> float:
    """The time a traffic reading is taken at: ``t_s``, but never later than ``now_s + horizon_s`` (the prediction
    limit). ``horizon_s=None`` is no limit."""
    return t_s if horizon_s is None else min(t_s, now_s + horizon_s)


def _is_merge_node(network: Network, node: str) -> bool:
    return len([e for e in network.edges if e[1] == node]) > 1


class AeroLinkAdvisor:
    """AI-assisted route advisor over a pluggable forecaster (``aerolink-gbm`` in production, ``cv`` as baseline)."""

    def __init__(self, network: Network, forecaster: Forecaster, cfg: AeroLinkConfig | None = None, k: int = 3):
        self.network = network
        self.forecaster = forecaster
        self.cfg = cfg or AeroLinkConfig()
        self.k = k
        self.world: WorldState | None = None
        self.start_local_hour = 0.0

    # --- live traffic picture -------------------------------------------------------------

    def bind(self, world: WorldState, controller: Any) -> None:
        """Called by the simulator once the world exists (``sim/runner.py``)."""
        self.world = world
        self.start_local_hour = float(controller.cfg.start_local_hour)

    def local_hour(self, t_s: float) -> float:
        return (self.start_local_hour + t_s / 3600.0) % 24.0

    def planned_flights(self) -> list[FlightPlan]:
        if self.world is None:
            return []
        return [ac.active_flight for ac in self.world.aircraft.values() if ac.active_flight is not None]

    # --- route requests -------------------------------------------------------------------

    def request_routes(
        self,
        origin: str,
        destination: str,
        t_s: float,
        planned: list[FlightPlan] | None = None,
        current_speed_mps: float | None = None,
        observed: TrafficObservation | None = None,
        traffic_horizon_s: float | None = None,
    ) -> list[RouteOption]:
        """Ranked options, best first. ``planned`` defaults to the bound world's flights. ``current_speed_mps`` is
        the aircraft's observed ground speed for an in-flight query; leave it out for a departure request (the
        forecaster then treats the flight as starting from rest). ``observed`` is what other aircraft were recently
        seen flying on the corridors (built from telemetry only); ``aerolink-gbm`` turns slow corridors into later
        ETAs. ``None`` (the default) leaves every ETA exactly as it was before this argument existed.
        ``traffic_horizon_s`` is the prediction limit: every traffic reading for a point reached later than
        ``t_s + traffic_horizon_s`` is read at ``t_s + traffic_horizon_s`` instead (ETAs are not changed). ``None``
        reads the whole forecast."""
        paths = self._candidate_paths(origin, destination)
        if not paths:
            return []
        planned = self.planned_flights() if planned is None else planned
        traffic = self._traffic(planned, t_s)
        options = [
            self._score(
                path,
                self._eta(path, t_s, planned, current_speed_mps, observed),
                t_s,
                traffic,
                planned,
                traffic_horizon_s,
            )
            for path in paths
        ]
        options.sort(key=lambda o: o.total_predicted_s)
        return options

    def _eta(
        self,
        path: list[str],
        t_s: float,
        planned: list[FlightPlan] | None,
        current_speed_mps: float | None = None,
        observed: TrafficObservation | None = None,
    ) -> EtaPrediction:
        """The forecaster's ETAs for ``path``. ``aerolink-gbm`` reads the traffic ahead, the time of day and the
        observed corridor speeds."""
        if isinstance(self.forecaster, GBMForecaster):
            self.forecaster.observed = observed
            nodes = set(path[1:])
            self.forecaster.traffic_ahead = float(sum(1 for p in planned or [] if nodes & set(p.eta_by_node)))
            self.forecaster.local_hour = self.local_hour(t_s)
        return self.forecaster.predict_eta(path, t_s, current_speed_mps=current_speed_mps)

    def fits_one_charge(self, path: list[str]) -> bool:
        """The simulator's own rule (``sim.reach.path_fits`` with a full battery): the trip energy leaves the
        configured reserve on landing. A route that fails it cannot be flown, so it is never offered."""
        return trip_energy_estimate(self.network, path, self.cfg.energy) <= 1.0 - self.cfg.energy.reserve_soc + 1e-9

    def _candidate_paths(self, origin: str, destination: str) -> list[list[str]]:
        all_paths = [p for p in self.network.shortest_paths(origin, destination, k=10) if self.fits_one_charge(p)]
        if not all_paths:
            return []
        selected: list[list[str]] = [all_paths[0]]
        for path in all_paths[1:]:
            if len(selected) >= self.k:
                break
            if all(_path_diversity(path, sp) < self.cfg.min_path_diversity for sp in selected):
                selected.append(path)
        return selected[: self.k]

    def _traffic(self, planned: list[FlightPlan] | None, t_s: float) -> TrafficForecast:
        """The traffic picture options are scored against: the planned flights."""
        return forecast_traffic(list(planned or []), self._capacities(planned))

    def _capacities(self, planned: list[FlightPlan] | None = None) -> dict[str, int]:
        caps: dict[str, int] = {}
        for nid, props in self.network.nodes.items():
            if "waypoint" in props.get("types", []):
                continue
            caps[nid] = node_capacity(props)
        return caps

    def _score(
        self,
        path: list[str],
        eta_pred: EtaPrediction,
        t_s: float,
        traffic: TrafficForecast,
        planned: list[FlightPlan] | None,
        traffic_horizon_s: float | None = None,
    ) -> RouteOption:
        dest = path[-1]
        dest_eta = next((e for e in eta_pred.etas if e.node == dest), eta_pred.etas[-1])
        eta_s = dest_eta.eta_p50
        window = (dest_eta.eta_p10, dest_eta.eta_p90)
        cruise = eta_s - t_s
        h = traffic_horizon_s
        pad_wait = self._predict_pad_wait(dest, clamp_time(eta_s, t_s, h), traffic)
        junction_wait = self._predict_junction_wait(path, eta_pred, traffic, t_s, h)
        risk = self._bunching_risk(path, eta_pred, planned, t_s, h)
        cost_terms = {
            "est_time_s": max(0.0, cruise),
            "expected_wait_s": pad_wait + junction_wait,
            "mu": self.cfg.mu_risk_s,
            "bunching_risk": risk,
        }
        total = cost_terms["est_time_s"] + cost_terms["expected_wait_s"] + self.cfg.mu_risk_s * risk
        traffic_level = traffic.level_at(dest, clamp_time(eta_s, t_s, h), "p90")
        reason = self._reason(path, cruise, pad_wait, junction_wait, risk, traffic, t_s, h)
        return RouteOption(
            path=path,
            eta_s=eta_s,
            eta_window_s=window,
            predicted_pad_wait_s=pad_wait,
            predicted_junction_wait_s=junction_wait,
            total_predicted_s=total,
            bunching_risk=risk,
            traffic=traffic_level,
            cost_terms=cost_terms,
            reason=reason,
        )

    def _predict_pad_wait(
        self,
        node: str,
        eta_s: float,
        traffic: TrafficForecast,
    ) -> float:
        node_traffic = traffic.bins.get(node)
        if node_traffic is None:
            return 0.0
        # Expected wait is proportional to how full the bin is at p90.
        b = int(eta_s // 60.0)
        p90 = node_traffic.p90_arrivals.get(b, 0.0)
        cap = node_traffic.capacity
        occupancy = min(1.0, p90 / max(1.0, cap))
        return 120.0 * occupancy

    def _predict_junction_wait(
        self,
        path: list[str],
        eta_pred: EtaPrediction,
        traffic: TrafficForecast,
        now_s: float = 0.0,
        horizon_s: float | None = None,
    ) -> float:
        """Wait at each merge node on the way, read at the time the aircraft is expected at that node (PLAN M5)."""
        wait = 0.0
        node_eta = {e.node: e.eta_p50 for e in eta_pred.etas}
        for node in path[1:-1]:
            if not _is_merge_node(self.network, node):
                continue
            node_traffic = traffic.bins.get(node)
            occupancy = 0.0
            if node_traffic is not None and node in node_eta:
                b = int(clamp_time(node_eta[node], now_s, horizon_s) // 60.0)
                p90 = node_traffic.p90_arrivals.get(b, 0.0)
                occupancy = min(1.0, p90 / max(1.0, node_traffic.capacity))
            wait += self.cfg.junction_service_s * occupancy
        return wait

    def _bunching_risk(
        self,
        path: list[str],
        eta_pred: EtaPrediction,
        planned: list[FlightPlan] | None,
        now_s: float = 0.0,
        horizon_s: float | None = None,
    ) -> float:
        """Probability-like overlap between this candidate and others at shared nodes."""
        if not planned:
            return 0.0
        risk = 0.0
        my_etas = {e.node: (e.eta_p10, e.eta_p50, e.eta_p90) for e in eta_pred.etas}
        for plan in planned or []:
            for node, eta in plan.eta_by_node.items():
                if node not in my_etas:
                    continue
                p10, p50, p90 = my_etas[node]
                if horizon_s is not None:  # read this candidate no later than the prediction limit
                    shift = max(0.0, p50 - (now_s + horizon_s))
                    p10, p50, p90 = p10 - shift, p50 - shift, p90 - shift
                # Overlap of intervals.
                overlap = max(0.0, min(p90, eta + 60.0) - max(p10, eta - 60.0))
                span = max(1.0, p90 - p10)
                risk += overlap / span
        return min(1.0, risk / max(1.0, len(path)))

    def _reason(
        self,
        path: list[str],
        cruise: float,
        pad_wait: float,
        junction_wait: float,
        risk: float,
        traffic: TrafficForecast,
        now_s: float = 0.0,
        horizon_s: float | None = None,
    ) -> str:
        dest = path[-1]
        dest_level = traffic.level_at(dest, clamp_time(cruise, now_s, horizon_s), "p90")
        parts = [f"cruise {cruise:.0f}s"]
        if pad_wait > 0:
            parts.append(f"pad wait {pad_wait:.0f}s")
        if junction_wait > 0:
            parts.append(f"junction wait {junction_wait:.0f}s")
        if risk > 0.05:
            parts.append(f"bunching risk {risk:.0%}")
        if dest_level != "low":
            parts.append(f"traffic at {dest} {dest_level}")
        return "; ".join(parts)


class AeroLinkRouteAdvisorWrapper:
    """``controller.RouteAdvisor`` adapter (paths in, paths out) that the simulator binds to its world."""

    def __init__(self, advisor: AeroLinkAdvisor):
        self.advisor = advisor

    def bind(self, world: WorldState, controller: Any) -> None:
        self.advisor.bind(world, controller)

    def request_routes(self, origin: str, destination: str, t_s: float) -> list[list[str]]:
        return [o.path for o in self.advisor.request_routes(origin, destination, t_s)]

    def predict(self, origin: str, destination: str, t_s: float) -> list[RouteOption]:
        return self.advisor.request_routes(origin, destination, t_s)
