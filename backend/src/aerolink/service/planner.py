"""Adapter from the pure calculation layer (AeroLink engine or shortest-path baseline) to contracts v5 messages,
plus the forecaster registry (``aerolink-gbm`` with a ``cv`` fallback).

Everything here is synchronous and side-effect free, so the service runs it in a worker
thread (``asyncio.to_thread``) and the same inputs always give the same options.
"""

from __future__ import annotations

import hashlib
import json
import logging
import math
import threading
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, cast
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from aerolink import contracts as v5
from aerolink.forecast.cv import CVForecaster
from aerolink.forecast.features import TrafficObservation, build_observation
from aerolink.forecast.gbm import GBMForecaster
from aerolink.forecast.interface import Forecaster
from aerolink.forecast.simdata import graph_context
from aerolink.network import SERVED_TYPE, Network
from aerolink.routing.aerolink import AeroLinkAdvisor, AeroLinkConfig, clamp_time
from aerolink.service.settings import Settings
from aerolink.sim.state import FlightPlan
from aerolink.traffic import TrafficForecast, forecast_traffic
from aerolink.vehicle import VEHICLE

if TYPE_CHECKING:
    from aerolink.service.state import LiveState

TrafficLevel = v5.TrafficLevel
FT_TO_M = 0.3048
RESPONSE_TTL_S = 60
Method = Literal["shortest", "aerolink"]
FL_TZ = ZoneInfo("America/New_York")  # the forecaster's time of day is local time
SHORTEST_WINDOW_S = 60.0  # the shortest-path baseline predicts no waits and a fixed +-60 s arrival window
log = logging.getLogger("aerolink.planner")
CONE_STEPS_MIN = tuple(range(0, 50, 5))


_R_EARTH_M = 6_371_000.0


def distance_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Haversine distance."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * _R_EARTH_M * math.asin(math.sqrt(a))


@dataclass(frozen=True)
class Eta:
    node: str
    eta_p10: datetime
    eta_p50: datetime
    eta_p90: datetime


def ts(t_s: float) -> datetime:
    return datetime.fromtimestamp(t_s, UTC)


def template_summary(response: dict, names: dict[str, str] | None = None) -> str:
    """The route explanation: deterministic text built from the cost terms (PLAN-Simplify D13). No language model."""
    names = names or {}
    routes = response["routes"]
    if not routes:
        return "No route is available right now."
    best = routes[0]
    dest = best["eta"][-1] if best.get("eta") else None
    place = names.get(dest["node"], dest["node"]) if dest else "your destination"
    total = round(best["est_time_s"] / 60) + round(best["expected_wait_s"] / 60)
    text = f"Recommended route: about {total} min to {place}, {best['traffic']} traffic."
    if len(routes) > 1:
        other = round(routes[1]["est_time_s"] / 60) + round(routes[1]["expected_wait_s"] / 60)
        diff = other - total
        if diff > 0:
            text += f" The next option takes {diff} min longer."
        elif diff < 0:
            # Ranked below despite being quicker: its cost (time + wait + risk) is higher, so the risk is.
            text += f" The next option is {-diff} min quicker but has a higher bunching risk."
        else:
            text += " The next option takes about as long."
    return text


def flight_plan(row: dict[str, Any]) -> FlightPlan:
    """A stored planned flight as the calculation layer's FlightPlan."""
    return FlightPlan(
        flight_id=UUID(row["flight_id"]),
        request_id=UUID(row["request_id"]),
        route_id=UUID(row["option"]["option_id"]),
        path=list(row["path"]),
        destination_node=row["destination"],
        departure_time=float(row["departure_s"]),
        eta_by_node={k: float(v) for k, v in row["eta_by_node"].items()},
        purpose="passenger",
    )


@dataclass(frozen=True)
class Option:
    """One route option in the shape both engines are reduced to before it becomes a contract Route."""

    path: list[str]
    eta_s: float
    wait_s: float
    risk: float
    reason: str
    mu: float
    traffic: TrafficLevel


class LiveAeroLinkAdvisor(AeroLinkAdvisor):
    """The AeroLink engine bound to live data instead of a simulated world.

    Nothing about routing changes. Only the two inputs the simulator normally supplies do: the planned flights
    (a snapshot the planner sets under its lock) and the local time of day (from the wall clock).
    """

    def __init__(self, *args: Any, **kwargs: Any):
        super().__init__(*args, **kwargs)
        self.snapshot: list[FlightPlan] = []

    def local_hour(self, t_s: float) -> float:
        d = datetime.fromtimestamp(t_s, FL_TZ)
        return d.hour + d.minute / 60.0 + d.second / 3600.0

    def planned_flights(self) -> list[FlightPlan]:
        return self.snapshot

    def etas(self, path: list[str], t_s: float, planned: list[FlightPlan], observed: TrafficObservation | None = None):
        """Per-node ETAs with the same context ``request_routes`` gave the forecaster for this path."""
        return self._eta(path, t_s, planned, None, observed)


NAMES = ("cv", "aerolink-gbm")
FALLBACK = "cv"


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


class ModelRegistry:
    """The two forecasters, each loaded once. ``default()`` falls back to ``cv`` (one logged warning) when the
    configured model cannot be loaded. ``settings.model_dir`` holds ``aerolink-gbm/``."""

    def __init__(self, network: Network, settings: Settings):
        self.network = network
        self.settings = settings
        self._locks = {n: threading.Lock() for n in NAMES}
        self._forecasters: dict[str, Forecaster] = {}
        self.info: dict[str, dict[str, Any]] = {}

    def get(self, name: str) -> Forecaster:
        if name not in NAMES:
            raise ValueError(f"unknown forecaster {name!r}; choose from {list(NAMES)}")
        if name not in self._forecasters:
            with self._locks[name]:
                if name not in self._forecasters:
                    self._load(name)
        return self._forecasters[name]

    def _load(self, name: str) -> None:
        info: dict[str, Any] = {"name": name, "version": name, "sha256": None}
        if name == "cv":
            fc: Forecaster = CVForecaster(self.network)
        else:
            mdir = self.settings.model_dir / "aerolink-gbm"
            fc = GBMForecaster.load(self.network, mdir)
            try:
                manifest = json.loads((mdir / "manifest.json").read_text())
            except (OSError, ValueError):
                manifest = {}
            info["version"] = str(manifest.get("sha256") or sha256_of(mdir / "model.joblib"))[:12]
            info["sha256"] = manifest.get("sha256")
        self._forecasters[name] = fc
        self.info[name] = info

    def default(self, name: str | None = None) -> Forecaster:
        name = name or self.settings.forecaster
        if name not in NAMES:
            raise ValueError(f"unknown forecaster {name!r}; choose from {list(NAMES)}")
        try:
            return self.get(name)
        except Exception as e:  # noqa: BLE001 - missing, corrupt or incompatible model file
            log.warning(
                "forecaster %s cannot be loaded (%s); falling back to %s",
                name,
                f"{e.__class__.__name__}: {e}"[:200],
                FALLBACK,
            )
            return self.get(FALLBACK)


class Planner:
    def __init__(
        self,
        network: Network,
        settings: Settings,
        forecaster: Forecaster | None = None,
        registry: ModelRegistry | None = None,
    ):
        self.network = network
        self.settings = settings
        if settings.method not in ("shortest", "aerolink"):
            raise ValueError(f"unknown route method {settings.method!r}: expected 'shortest' or 'aerolink'")
        self.method: Method = settings.method
        self.registry = registry or ModelRegistry(network, settings)
        self.forecaster: Forecaster = forecaster or self.registry.default(settings.forecaster)
        self.live: LiveState | None = None  # the runtime's live tracks; set by Runtime
        self.lock = threading.RLock()  # engines keep per-request context, so planning is serialised
        self._engines: dict[int, LiveAeroLinkAdvisor] = {}
        self.names = {nid: p.get("name", nid) for nid, p in network.nodes.items()}

    # --- forecaster and engines -------------------------------------------------------------
    def set_forecaster(self, name: str) -> None:
        """Switch the forecaster. Weights already in memory are not reloaded."""
        self.forecaster = self.registry.get(name)

    @property
    def engine(self) -> LiveAeroLinkAdvisor:
        key = id(self.forecaster)
        if key not in self._engines:
            self._engines[key] = LiveAeroLinkAdvisor(self.network, self.forecaster, AeroLinkConfig())
        return self._engines[key]

    @property
    def degraded(self) -> bool:
        return (
            self.method == "aerolink"
            and self.settings.forecaster == "aerolink-gbm"
            and self.forecaster.name != "aerolink-gbm"
        )

    @property
    def model_version(self) -> str:
        return str(self.registry.info.get(self.forecaster.name, {}).get("version", self.forecaster.name))

    # --- origin snapping -------------------------------------------------------------------
    def snap(self, lat: float, lon: float) -> str | None:
        """Nearest node an aircraft may start from, within the snap radius.

        Waypoints, or landing sites an aircraft can be sent to. A first cut of ARCHITECTURE §12.2's constraint-checked
        connector: the straight hop to the node is not checked against no-go airspace yet.
        """
        best, best_d = None, self.settings.snap_radius_m
        for nid, props in self.network.nodes.items():
            if "lat" not in props or self.network.graph.degree(nid) == 0:
                continue
            if "waypoint" not in props.get("types", []) and SERVED_TYPE not in self.network.serves(nid):
                continue
            d = distance_m(lat, lon, props["lat"], props["lon"])
            if d <= best_d:
                best, best_d = nid, d
        return best

    def nearest_node(self, lat: float, lon: float) -> str:
        """Nearest connected node."""
        k = math.cos(math.radians(lat))
        return min(
            (n for n in self.network.nodes if self.network.graph.degree(n) > 0),
            key=lambda n: (self.network.nodes[n]["lat"] - lat) ** 2 + ((self.network.nodes[n]["lon"] - lon) * k) ** 2,
        )

    def next_node(self, path: list[str], lat: float, lon: float) -> str:
        """The first node of ``path`` still ahead of an aircraft at (lat, lon)."""
        _, i = graph_context(self.network, path, lat, lon)
        return path[min(i, len(path) - 1)]

    # --- traffic -------------------------------------------------------------------------
    def traffic(self, planned: Iterable[FlightPlan], t_s: float | None = None) -> TrafficForecast:
        """The traffic forecast from the planned flights (both methods read the same picture)."""
        return forecast_traffic(list(planned), self.capacities())

    def capacities(self) -> dict[str, int]:
        return self.engine._capacities()

    @staticmethod
    def level(forecast: TrafficForecast, node: str, t_s: float) -> TrafficLevel:
        return cast(TrafficLevel, forecast.level_at(node, t_s, "p90"))

    def edge_levels(self, forecast: TrafficForecast, u: str, v: str, t_s: float) -> TrafficLevel:
        """An edge is as busy as the busier of its two ends (the forecast is per node)."""
        order = {"low": 0, "moderate": 1, "heavy": 2}
        return max((self.level(forecast, n, t_s) for n in (u, v)), key=order.__getitem__)

    def _engine_extras(self, t_s: float) -> dict[str, Any]:
        """The live inputs of the engine call: what the aircraft in the air were recently seen flying on each corridor
        (``observed=``, built from ``Runtime.live`` on the same clock as ``t_s``). Nothing is passed with no tracks."""
        if self.live is None:
            return {}
        fixes = {a: list(t.history) for a, t in list(self.live.tracks.items()) if t.history}  # a copy: the loop writes
        if not fixes:
            return {}
        return {"observed": build_observation(self.network, fixes, t_s)}

    def _cruise_s(self, path: list[str]) -> float:
        return self.network.route_length_m(path) / VEHICLE.cruise_speed_mps

    # --- options --------------------------------------------------------------------------------
    def _options(
        self,
        origin: str,
        destination: str,
        t_s: float,
        planned: list[FlightPlan],
        extras: dict[str, Any],
        traffic_horizon_s: float | None = None,
    ) -> list[Option]:
        with self.lock:
            if self.method == "aerolink":
                eng = self.engine
                eng.snapshot = planned
                return [
                    Option(
                        o.path,
                        o.eta_s,
                        o.predicted_pad_wait_s + o.predicted_junction_wait_s,
                        o.bunching_risk,
                        o.reason,
                        o.cost_terms["mu"],
                        cast(TrafficLevel, o.traffic),
                    )
                    for o in eng.request_routes(
                        origin, destination, t_s, planned, traffic_horizon_s=traffic_horizon_s, **extras
                    )
                ]
            forecast = self.traffic(planned, t_s)
            paths = self.network.shortest_paths(origin, destination, k=3)
            costs = sorted((self._cruise_s(p), i, p) for i, p in enumerate(paths))  # shortest first
            return [
                Option(
                    p,
                    t_s + cruise,
                    0.0,
                    0.0,
                    f"cruise {cruise:.0f}s",
                    0.0,
                    self.level(forecast, destination, clamp_time(t_s + cruise, t_s, traffic_horizon_s)),
                )
                for cruise, _, p in costs
            ]

    # --- contracts v5 route response (the shape EPIC-04 serves) ------------------------------------------
    def plan_v5(
        self,
        *,
        request_id: UUID,
        aircraft_id: str,
        origin: str | None,
        destination: str,
        now: datetime,
        planned: list[FlightPlan],
        traffic_horizon_s: float | None = None,
    ) -> v5.RouteResponse:
        """Ranked route options as a contracts-v5 ``route-response``: the engine's cost terms mapped to the contract.

        ``cost.travel_time_s`` is T (cruise time plus predicted waits), ``cost.congestion_penalty`` is the engine's
        ``bunching_risk`` (P), ``cost.lambda`` its ``mu_risk_s`` and ``cost.total`` is C = T + lambda * P. The
        shortest-path baseline is always among the options and marked ``is_shortest``; the first option is the
        recommended one. ``traffic_horizon_s`` is the prediction limit (traffic read no later than ``now + H``; ETAs are
        unchanged); ``None`` reads the whole forecast. ``degraded`` is true when the ``cv`` fallback stood in for the
        configured forecaster.
        """
        t_s = now.timestamp()
        degraded = (
            self.method == "aerolink"
            and self.settings.forecaster == "aerolink-gbm"
            and self.forecaster.name != "aerolink-gbm"
        )
        base: dict[str, Any] = dict(
            schema_version=v5.SCHEMA_VERSION,
            message_id=uuid4(),
            request_id=request_id,
            aircraft_id=aircraft_id,
            method=self.method,
            forecast_time=now,
            forecaster=self.forecaster.name if self.method == "aerolink" else "cv",
            degraded=degraded,
            graph_version=self.settings.graph_version,
            constraints_cycle=self.settings.constraints_cycle,
        )

        def no_route(reason: str) -> v5.RouteResponse:
            return v5.RouteResponse(**base, status="no_route", reason=reason[:200], options=[])

        if destination not in self.network.nodes:
            return no_route(f"unknown destination {destination}")
        if SERVED_TYPE not in self.network.serves(destination):
            return no_route(f"{destination} is not a site an aircraft can fly to")
        if origin is None:
            return no_route("no position fix within range of the corridor network")
        if origin == destination:
            return no_route("already at the destination")
        extras = self._engine_extras(t_s)  # built once: the options and the ETAs shown see the same observation
        options = self._options(origin, destination, t_s, planned, extras, traffic_horizon_s)
        if not options:
            return no_route(f"no corridor path from {origin} to {destination}")
        shortest = self.network.shortest_paths(origin, destination, k=1)[0]
        if all(o.path != shortest for o in options):  # the baseline is always offered, ranked wherever it falls
            cruise = self._cruise_s(shortest)
            baseline = Option(shortest, t_s + cruise, 0.0, 0.0, f"cruise {cruise:.0f}s", 0.0, "low")
            options = [*options[:2], baseline]
        built = [
            self._option_v5(
                o,
                t_s,
                planned,
                extras,
                is_recommended=i == 0,
                is_shortest=o.path == shortest,
                horizon_s=traffic_horizon_s,
            )
            for i, o in enumerate(options[:3])
        ]
        texts = self._explanations(options[:3], built, t_s)
        return v5.RouteResponse(
            **base,
            status="ok",
            reason=None,
            options=[o.model_copy(update={"explanation": texts[i]}) for i, o in enumerate(built)],
        )

    def _option_v5(
        self,
        o: Option,
        t_s: float,
        planned: list[FlightPlan],
        extras: dict[str, Any],
        *,
        is_recommended: bool,
        is_shortest: bool,
        horizon_s: float | None = None,
    ) -> v5.RouteOption:
        etas = self._etas(o.path, t_s, planned, extras)
        at = {o.path[0]: t_s} | {e.node: e.eta_p50.timestamp() for e in etas}
        dest = etas[-1]
        wait = o.wait_s
        risk = min(1.0, max(0.0, o.risk))
        travel = max(0.0, o.eta_s - t_s) + wait
        forecast = self.traffic(planned, t_s)
        segments = []
        for u, w in zip(o.path, o.path[1:], strict=False):
            ends = [(n, clamp_time(at[n], t_s, horizon_s)) for n in (u, w) if n in at]
            levels = [self.level(forecast, n, t) for n, t in ends]
            expected = max(
                (forecast.bins[n].p50_arrivals.get(int(t // 60.0), 0.0) for n, t in ends if n in forecast.bins),
                default=0.0,
            )
            segments.append(
                v5.SegmentCongestion(
                    from_=u,
                    to=w,
                    enter_at=ts(at[u]),
                    level=max(levels, key=("low", "moderate", "heavy").index) if levels else "low",
                    expected_aircraft=round(expected, 3),
                )
            )
        return v5.RouteOption(
            option_id=uuid4(),
            is_recommended=is_recommended,
            is_shortest=is_shortest,
            distance_m=self.network.route_length_m(o.path),
            path=o.path,
            waypoints=self._waypoints(o.path),
            eta=v5.EtaWindow(
                time=ts(dest.eta_p50.timestamp() + wait),
                p10=ts(dest.eta_p10.timestamp() + wait),
                p90=ts(dest.eta_p90.timestamp() + wait),
            ),
            cost=v5.Cost(travel_time_s=travel, congestion_penalty=risk, lambda_=o.mu, total=travel + o.mu * risk),
            segments=segments,
            explanation="pending",
        )

    def _explanations(self, options: list[Option], built: list[v5.RouteOption], t_s: float) -> list[str]:
        """Deterministic template text per option (PLAN-Simplify D13). The recommended option's text is the
        pinned route summary; the others say how they compare with it."""

        def view(o: Option) -> dict[str, Any]:
            return {
                "est_time_s": max(0.0, o.eta_s - t_s),
                "expected_wait_s": o.wait_s,
                "traffic": o.traffic,
                "eta": [{"node": o.path[-1]}],
            }

        def minutes(o: v5.RouteOption) -> int:
            return round(o.cost.travel_time_s / 60)

        out = [template_summary({"routes": [view(o) for o in options[:2]]}, self.names)]
        best = built[0]
        for o, opt in zip(built[1:], options[1:], strict=False):
            label = "Shortest path" if o.is_shortest else "Alternative"
            place = self.names.get(o.path[-1], o.path[-1])
            text = f"{label}: about {minutes(o)} min to {place}, {opt.traffic} traffic."
            diff = minutes(o) - minutes(best)
            if diff > 0:
                text += f" It takes {diff} min longer than the recommended route."
            elif diff < 0:
                text += f" It is {-diff} min quicker but has a higher bunching risk."
            else:
                text += " It takes about as long as the recommended route."
            out.append(text)
        return out

    def _etas(self, path: list[str], t_s: float, planned: list[FlightPlan], extras: dict[str, Any]) -> list[Eta]:
        with self.lock:
            if self.method == "aerolink":
                pred = self.engine.etas(path, t_s, planned, **extras)
            else:  # the shortest-path baseline has no learned ETA: constant cruise speed
                pred = self.registry.get("cv").predict_eta(path, t_s)
        return [
            Eta(node=e.node, eta_p10=ts(e.eta_p10), eta_p50=ts(e.eta_p50), eta_p90=ts(e.eta_p90))
            for e in pred.etas
            if e.node != path[0]
        ] or [Eta(node=path[-1], eta_p10=ts(t_s), eta_p50=ts(t_s), eta_p90=ts(t_s))]

    def _waypoints(self, path: list[str]) -> list[tuple[float, float, float]]:
        """The corridor polyline at each edge's band mid-altitude: what a map draws."""
        out: list[tuple[float, float, float]] = []
        for u, v in zip(path, path[1:], strict=False):
            edge = self.network.edge_between(u, v)
            alt = (edge.band_floor_ft + edge.band_ceiling_ft) / 2 * FT_TO_M
            pts = edge.oriented_geometry(u)
            for lon, lat in pts if not out else pts[1:]:
                out.append((lat, lon, alt))
        return out

    def option_for_path(self, path: list[str], t_s: float, planned: list[FlightPlan]) -> v5.RouteOption:
        """A route option for a path somebody already flies (a simulated aircraft's plan), scored like the others."""
        shortest = self.network.shortest_paths(path[0], path[-1], k=1)[0]
        cruise = self._cruise_s(path)
        extras = self._engine_extras(t_s)
        eta = self._etas(path, t_s, planned, extras)[-1].eta_p50.timestamp()
        o = Option(path, max(eta, t_s + cruise), 0.0, 0.0, f"cruise {cruise:.0f}s", 0.0, "low")
        built = self._option_v5(o, t_s, planned, extras, is_recommended=False, is_shortest=path == shortest)
        text = f"Flown route: about {round(built.cost.travel_time_s / 60)} min to {self.names.get(path[-1], path[-1])}."
        return built.model_copy(update={"explanation": text})

    # --- in-flight reroute (service/reroute.py) -------------------------------------------------------
    def seconds_to_node(self, node: str, position: tuple[float, float, float]) -> float:
        """Seconds to ``node`` from ``position`` (lat, lon, ground speed): the rule ``Runtime.live_eta`` uses."""
        lat, lon, speed = position
        p = self.network.nodes[node]
        return distance_m(lat, lon, p["lat"], p["lon"]) / max(speed, 20.0)

    def leg_seconds(
        self, path: list[str], from_index: int, t_s: float, planned: list[FlightPlan], extras: dict[str, Any]
    ) -> list[float]:
        """Seconds per edge of ``path[from_index:]`` for an aircraft at ``path[from_index]`` at ``t_s``: the larger of
        the AI's p50 leg time and the leg time at the corridor speed observed now (``extras["observed"]``)."""
        sub = path[from_index:]
        at = {e.node: e.eta_p50.timestamp() for e in self._etas(sub, t_s, planned, extras)}
        observed: TrafficObservation | None = extras.get("observed")
        prev, out = t_s, []
        for u, v in zip(sub, sub[1:], strict=False):
            t = max(prev, at.get(v, prev))
            leg = t - prev
            prev = t
            ratio = observed.edge_ratio.get(self.network.edge_between(u, v).edge_id) if observed else None
            if ratio is not None:
                leg = max(leg, self.network.edge_between(u, v).length_m / (VEHICLE.cruise_speed_mps * max(ratio, 0.05)))
            out.append(leg)
        return out

    def remaining_s(
        self,
        path: list[str],
        from_index: int,
        now: float,
        position: tuple[float, float, float],
        planned: list[FlightPlan],
        extras: dict[str, Any],
    ) -> float:
        """Predicted seconds from now to the end of ``path`` for an aircraft at ``position`` (lat, lon, ground speed)
        whose next node is ``path[from_index]``."""
        to_next = self.seconds_to_node(path[from_index], position)
        return to_next + sum(self.leg_seconds(path, from_index, now + to_next, planned, extras))

    def reroute_option(
        self,
        path: list[str],
        from_index: int,
        now: float,
        planned: list[FlightPlan],
        prev_option: v5.RouteOption,
        position: tuple[float, float, float],
        extras: dict[str, Any] | None = None,
    ) -> v5.RouteOption:
        """The whole new route of an aircraft that switches to ``path`` in flight (``path[:from_index]`` is as before).
        Segments before ``from_index`` are the previous option's; the rest are scored from the aircraft's time at
        ``path[from_index]``."""
        extras = self._engine_extras(now) if extras is None else extras
        to_next = self.seconds_to_node(path[from_index], position)
        t0 = now + to_next
        sub = path[from_index:]
        etas = self._etas(sub, t0, planned, extras)
        at = {sub[0]: t0} | {e.node: e.eta_p50.timestamp() for e in etas}
        dest = etas[-1]
        remaining = to_next + sum(self.leg_seconds(path, from_index, t0, planned, extras))
        arrival = now + remaining  # the arrival time follows the combined (AI and observed) remaining time
        shift = arrival - dest.eta_p50.timestamp()  # the AI's window keeps its width
        forecast = self.traffic(planned, now)
        before = {(s.from_, s.to): s for s in prev_option.segments}
        segments: list[v5.SegmentCongestion] = []
        for i, (u, w) in enumerate(zip(path, path[1:], strict=False)):
            if i < from_index and (u, w) in before:
                segments.append(before[(u, w)])
                continue
            ends = [(n, at.get(n, now)) for n in (u, w)]
            levels = [self.level(forecast, n, t) for n, t in ends]
            expected = max(
                (forecast.bins[n].p50_arrivals.get(int(t // 60.0), 0.0) for n, t in ends if n in forecast.bins),
                default=0.0,
            )
            segments.append(
                v5.SegmentCongestion(
                    from_=u,
                    to=w,
                    enter_at=ts(at.get(u, now)),
                    level=max(levels, key=("low", "moderate", "heavy").index),
                    expected_aircraft=round(expected, 3),
                )
            )
        common = 0
        while common < min(len(path), len(prev_option.path)) and path[common] == prev_option.path[common]:
            common += 1
        via = path[min(common, len(path) - 1)]  # the first node of the new route that the old one did not have
        shortest = self.network.shortest_paths(path[0], path[-1], k=1)[0]
        place, where = self.names.get(path[-1], path[-1]), self.names.get(via, via)
        text = f"Rerouted in flight: about {round(remaining / 60)} min to {place} via {where}."
        return v5.RouteOption(
            option_id=uuid4(),
            is_recommended=True,
            is_shortest=path == shortest,
            distance_m=self.network.route_length_m(path),
            path=path,
            waypoints=self._waypoints(path),
            eta=v5.EtaWindow(
                time=ts(arrival),
                p10=ts(dest.eta_p10.timestamp() + shift),
                p90=ts(dest.eta_p90.timestamp() + shift),
            ),
            cost=v5.Cost(travel_time_s=remaining, congestion_penalty=0.0, lambda_=0.0, total=remaining),
            segments=segments,
            explanation=text,
        )

    def edge_traffic(self, planned: list[FlightPlan], t_s: float) -> list[v5.EdgeTraffic]:
        """Per corridor edge: the level now, in 15 and in 30 minutes (the busier of its two ends)."""
        forecast = self.traffic(planned, t_s)
        out = []
        for (a, b), edge in sorted(self.network.edges.items()):
            if a > b or edge.kind != "corridor":
                continue
            out.append(
                v5.EdgeTraffic(
                    edge=f"{a}->{b}",
                    now=self.edge_levels(forecast, a, b, t_s),
                    in_15_min=self.edge_levels(forecast, a, b, t_s + 900),
                    in_30_min=self.edge_levels(forecast, a, b, t_s + 1800),
                )
            )
        return out[:200]


def option_eta_by_node(option: v5.RouteOption) -> dict[str, float]:
    """Node -> unix seconds the aircraft reaches it, from the option's segments and arrival time."""
    out = {seg.from_: seg.enter_at.timestamp() for seg in option.segments}
    out[option.path[-1]] = option.eta.time.timestamp()
    return out
