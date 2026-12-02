"""Shared geometry and feature builders for the trained forecaster (PLAN E5.3).

Positions are turned into a local east/north/up frame in metres (flat-earth around the
current fix; error < 0.1% over the 300 s horizons used here). The same helpers are used
for real flights (adsb.lol) and simulated ones, so one model trains on both.

Position-head targets are residuals over constant velocity in the aircraft's own frame:
``along`` (ahead of / behind the CV point), ``cross`` (right / left of the CV line) and
``up``. Turning and speed changes show up there directly, which is easier to learn than
east/north residuals that depend on the heading.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

import numpy as np

from aerolink.vehicle import VEHICLE

if TYPE_CHECKING:
    from aerolink.network import Network

EARTH_R_M = 6_371_008.8
POSITION_HORIZONS_S = [30, 60, 120, 300]
HISTORY_S = 60  # seconds of 1 Hz history a position sample carries

# ADS-B emitter category -> label kept on real-data samples (realdata/samples.py). Not a model feature:
# the models do not use the aircraft class (PLAN-Simplify D7).
CATEGORY_TO_VEHICLE = {"A1": "light", "A7": "rotor"}

POSITION_FEATURES = [
    "horizon_s",
    "hour",
    "speed_mps",
    "speed_mean_30",
    "speed_std_30",
    "accel_10",
    "accel_30",
    "turn_rate_10",
    "turn_rate_30",
    "vrate_mps",
    "vrate_mean_30",
    "alt_m",
    "speed_bias",
    # Graph context: NaN for real flights (they don't fly AeroLink corridors).
    "dist_next_node_m",
    "turn_at_next_deg",
    "remaining_route_m",
]


def to_local(lat: np.ndarray, lon: np.ndarray, lat0: float, lon0: float) -> tuple[np.ndarray, np.ndarray]:
    """(east_m, north_m) of points relative to (lat0, lon0)."""
    k = math.cos(math.radians(lat0))
    east = np.radians(np.asarray(lon, dtype=float) - lon0) * EARTH_R_M * k
    north = np.radians(np.asarray(lat, dtype=float) - lat0) * EARTH_R_M
    return east, north


def from_local(east: float, north: float, lat0: float, lon0: float) -> tuple[float, float]:
    k = math.cos(math.radians(lat0))
    return lat0 + math.degrees(north / EARTH_R_M), lon0 + math.degrees(east / (EARTH_R_M * k))


def _course(de: np.ndarray, dn: np.ndarray) -> np.ndarray:
    return np.degrees(np.arctan2(de, dn)) % 360.0


def _wrap180(a: np.ndarray | float) -> np.ndarray | float:
    return (np.asarray(a) + 180.0) % 360.0 - 180.0


def cv_state(history: np.ndarray) -> tuple[float, float]:
    """(speed m/s, course deg) from the last two 1 Hz fixes, exactly like ``CVForecaster``."""
    lat0, lon0 = float(history[-1, 0]), float(history[-1, 1])
    e, n = to_local(history[-2:, 0], history[-2:, 1], lat0, lon0)
    de, dn = float(e[1] - e[0]), float(n[1] - n[0])
    return math.hypot(de, dn), float(_course(np.array(de), np.array(dn)))


def kinematics(history: np.ndarray) -> dict[str, float]:
    """Kinematic features from a (T, 3) array of (lat, lon, alt_m), 1 Hz, oldest first."""
    lat0, lon0 = float(history[-1, 0]), float(history[-1, 1])
    e, n = to_local(history[:, 0], history[:, 1], lat0, lon0)
    de, dn = np.diff(e), np.diff(n)
    speed = np.hypot(de, dn)
    course = _course(de, dn)
    up = history[:, 2]
    vrate = np.diff(up)

    def turn_rate(window: int) -> float:
        w = min(window, len(course) - 1)
        if w < 1:
            return 0.0
        return float(np.sum(_wrap180(np.diff(course[-w - 1 :]))) / w)

    def accel(window: int) -> float:
        w = min(window, len(speed) - 1)
        return float((speed[-1] - speed[-1 - w]) / w) if w >= 1 else 0.0

    last30 = speed[-30:]
    return {
        "speed_mps": float(speed[-1]),
        "speed_mean_30": float(last30.mean()),
        "speed_std_30": float(last30.std()),
        "accel_10": accel(10),
        "accel_30": accel(30),
        "turn_rate_10": turn_rate(10),
        "turn_rate_30": turn_rate(30),
        "vrate_mps": float(vrate[-1]),
        "vrate_mean_30": float(vrate[-30:].mean()),
        "alt_m": float(up[-1]),
        "speed_bias": float(speed[-1] / max(1.0, speed.mean())),
    }


def cv_point(history: np.ndarray, horizon_s: float) -> tuple[float, float]:
    """CV-predicted (east, north) displacement from the last fix."""
    speed, course = cv_state(history)
    c = math.radians(course)
    return speed * horizon_s * math.sin(c), speed * horizon_s * math.cos(c)


def to_track_frame(de: float, dn: float, course_deg: float) -> tuple[float, float]:
    """East/north offset -> (along, cross) in a frame aligned with the course (cross > 0 = right)."""
    c = math.radians(course_deg)
    return de * math.sin(c) + dn * math.cos(c), de * math.cos(c) - dn * math.sin(c)


def from_track_frame(along: float, cross: float, course_deg: float) -> tuple[float, float]:
    c = math.radians(course_deg)
    return along * math.sin(c) + cross * math.cos(c), along * math.cos(c) - cross * math.sin(c)


def position_row(
    history: np.ndarray,
    horizon_s: int,
    hour: float | None,
    graph: dict[str, float] | None = None,
) -> list[float]:
    """One feature row (``POSITION_FEATURES`` order) for one horizon."""
    k = kinematics(history)
    g = graph or {}
    values = {
        "horizon_s": float(horizon_s),
        "hour": math.nan if hour is None else float(hour),
        **k,
        "dist_next_node_m": g.get("dist_next_node_m", math.nan),
        "turn_at_next_deg": g.get("turn_at_next_deg", math.nan),
        "remaining_route_m": g.get("remaining_route_m", math.nan),
    }
    return [values[f] for f in POSITION_FEATURES]


def position_targets(history: np.ndarray, future: np.ndarray, horizon_s: int) -> tuple[float, float, float]:
    """Residual (along, cross, up) of the true position at ``horizon_s`` over the CV point.

    ``future`` is the true (lat, lon, alt_m) at the horizon.
    """
    lat0, lon0 = float(history[-1, 0]), float(history[-1, 1])
    te, tn = to_local(np.array([future[0]]), np.array([future[1]]), lat0, lon0)
    ce, cn = cv_point(history, horizon_s)
    _, course = cv_state(history)
    along, cross = to_track_frame(float(te[0]) - ce, float(tn[0]) - cn, course)
    return along, cross, float(future[2] - history[-1, 2])


# --- ETA head -----------------------------------------------------------------------------

ETA_FEATURES = [
    "hour",
    "remaining_m",
    "cv_remaining_s",
    "speed_mps",
    "speed_ratio",
    "nodes_left",
    "merges_left",
    "from_rest",  # 1 = a departure query (no observed speed yet), 0 = an in-flight one
    "traffic_ahead",
    # Observed corridor speed (EPIC-08 P2.2): how much slower than nominal the aircraft seen recently on the path's
    # edges are flying. NaN when no observation is given or none covers the path.
    "obs_extra_frac",  # extra time implied by the observed slow edges, as a share of the CV time
    "obs_min_ratio",  # slowest observed edge: mean ground speed / nominal cruise speed
    "obs_edges",  # number of the path's edges with an observation
]


# --- observed traffic state (EPIC-08 P2.2) -------------------------------------------------------

OBS_WINDOW_S = 300.0  # how far back observations look
OBS_SAMPLE_EVERY_S = 5.0  # telemetry is thinned to one record per aircraft per this many seconds
OBS_MIN_SAMPLES = 3  # an edge needs this many samples in the window to count as observed
OBS_SNAP_M = 400.0  # a fix further than this from an edge's centreline is not on that edge
OBS_END_MARGIN_M = 2_000.0  # fixes this close to an edge's end nodes are skipped (take-off, approach, holds)
OBS_ALT_SLACK_M = 30.0  # a fix must be at the edge's cruise band (floor - slack) or above


@dataclass(frozen=True)
class TrafficObservation:
    """What other aircraft were recently seen doing on each corridor edge: the one input of the traffic-state feature.

    Built only from telemetry (time, position, altitude, ground speed) up to ``t_s``; nothing in it comes from the
    scenario, the plans or the future. ``edge_ratio`` maps an edge id to the mean observed ground speed divided by the
    nominal cruise speed over the last ``window_s`` seconds, ``edge_samples`` to the number of samples behind it. Only
    edges with at least ``OBS_MIN_SAMPLES`` samples appear.
    """

    t_s: float
    window_s: float = OBS_WINDOW_S
    edge_ratio: dict[str, float] = field(default_factory=dict)
    edge_samples: dict[str, int] = field(default_factory=dict)

    def path_features(
        self, network: Network, path: list[str], first_edge_m: float | None = None
    ) -> tuple[float, float, int]:
        """(extra seconds implied by the slow edges, slowest observed ratio, observed edge count) for ``path``.

        Extra seconds = sum over observed edges of length / nominal speed * (1 / ratio - 1), only where ratio < 1.
        ``first_edge_m`` (an in-flight query) is how much of the path's first edge is still ahead; the part already
        flown does not count.
        ``nan`` for the extra seconds and the ratio when no edge of the path is observed.
        """
        cruise = VEHICLE.cruise_speed_mps
        extra = 0.0
        slowest = math.inf
        n = 0
        for i, (a, b) in enumerate(zip(path, path[1:], strict=False)):
            edge = network.edge_between(a, b)
            ratio = self.edge_ratio.get(edge.edge_id)
            if ratio is None:
                continue
            n += 1
            slowest = min(slowest, ratio)
            if ratio < 1.0:
                length = edge.length_m if i > 0 or first_edge_m is None else min(first_edge_m, edge.length_m)
                extra += length / cruise * (1.0 / max(ratio, 0.1) - 1.0)
        if n == 0:
            return math.nan, math.nan, 0
        return extra, slowest, n


class TrafficObserver:
    """Collects telemetry and answers ``observe(t_s)``: the ``TrafficObservation`` as of ``t_s``.

    The same class serves training (replaying a simulated run's telemetry) and serving (the harness and the live
    service), so the feature cannot drift between them. Only records with time <= ``t_s`` are used.
    """

    def __init__(self, network: Network, window_s: float = OBS_WINDOW_S, sample_every_s: float = OBS_SAMPLE_EVERY_S):
        self.network = network
        self.window_s = window_s
        self.sample_every_s = sample_every_s
        edges = {e.edge_id: e for e in network.edges.values()}
        self._ids = sorted(edges)
        lats = [lat for e in edges.values() for _, lat in e.geometry]
        lons = [lon for e in edges.values() for lon, _ in e.geometry]
        self._lat0, self._lon0 = float(np.mean(lats)), float(np.mean(lons))
        a_pts: list[tuple[float, float]] = []
        b_pts: list[tuple[float, float]] = []
        seg_edge: list[int] = []
        for k, eid in enumerate(self._ids):
            xy = [self._xy(lat, lon) for lon, lat in edges[eid].geometry]
            for p, q in zip(xy, xy[1:], strict=False):
                a_pts.append(p)
                b_pts.append(q)
                seg_edge.append(k)
        self._a, self._b = np.array(a_pts), np.array(b_pts)
        self._seg_edge = np.array(seg_edge)
        self._floor_m = np.array([edges[i].band_floor_ft * 0.3048 for i in self._ids])
        self._end_a = np.array([self._node_xy(edges[i].source) for i in self._ids])
        self._end_b = np.array([self._node_xy(edges[i].target) for i in self._ids])
        self._pending: list[tuple[float, float, float, float, float]] = []  # t, x, y, alt, speed
        self._last_kept: dict[str, float] = {}
        self._t = np.zeros(0)
        self._e = np.zeros(0, dtype=int)
        self._v = np.zeros(0)

    def _xy(self, lat: float, lon: float) -> tuple[float, float]:
        k = math.cos(math.radians(self._lat0))
        return (
            math.radians(lon - self._lon0) * EARTH_R_M * k,
            math.radians(lat - self._lat0) * EARTH_R_M,
        )

    def _node_xy(self, node: str) -> tuple[float, float]:
        n = self.network.nodes[node]
        return self._xy(n["lat"], n["lon"])

    def add(self, t_s: float, aircraft_id: str, lat: float, lon: float, alt_m: float, ground_speed_mps: float) -> None:
        """Record one telemetry fix (thinned to one per aircraft per ``sample_every_s``)."""
        last = self._last_kept.get(aircraft_id)
        if last is not None and 0.0 <= t_s - last < self.sample_every_s:
            return
        self._last_kept[aircraft_id] = t_s
        x, y = self._xy(lat, lon)
        self._pending.append((t_s, x, y, alt_m, ground_speed_mps))

    def _flush(self) -> None:
        if not self._pending:
            return
        t, x, y, alt, v = (np.array(c) for c in zip(*self._pending, strict=True))
        self._pending = []
        p = np.stack([x, y], axis=1)
        ab = self._b - self._a
        ap = p[:, None, :] - self._a[None, :, :]
        u = np.clip((ap * ab[None]).sum(-1) / np.maximum((ab * ab).sum(-1), 1e-9)[None], 0.0, 1.0)
        d = np.linalg.norm(ap - u[..., None] * ab[None], axis=-1)
        best = d.argmin(axis=1)
        dist = d[np.arange(len(p)), best]
        edge = self._seg_edge[best]
        near_a = np.linalg.norm(p - self._end_a[edge], axis=1)
        near_b = np.linalg.norm(p - self._end_b[edge], axis=1)
        ok = (
            (dist <= OBS_SNAP_M)
            & (alt >= self._floor_m[edge] - OBS_ALT_SLACK_M)
            & (near_a >= OBS_END_MARGIN_M)
            & (near_b >= OBS_END_MARGIN_M)
        )
        if not ok.any():
            return
        t, edge, v = t[ok], edge[ok], v[ok]
        order = np.argsort(t, kind="stable")
        self._t = np.concatenate([self._t, t[order]])
        self._e = np.concatenate([self._e, edge[order]])
        self._v = np.concatenate([self._v, v[order]])
        if len(self._t) > 1 and np.any(np.diff(self._t) < 0):
            o = np.argsort(self._t, kind="stable")
            self._t, self._e, self._v = self._t[o], self._e[o], self._v[o]

    def observe(self, t_s: float) -> TrafficObservation:
        self._flush()
        lo = int(np.searchsorted(self._t, t_s - self.window_s, side="right"))
        hi = int(np.searchsorted(self._t, t_s, side="right"))
        e, v = self._e[lo:hi], self._v[lo:hi]
        n = np.bincount(e, minlength=len(self._ids))
        total = np.bincount(e, weights=v, minlength=len(self._ids))
        cruise = VEHICLE.cruise_speed_mps
        ratio: dict[str, float] = {}
        samples: dict[str, int] = {}
        for k in np.flatnonzero(n >= OBS_MIN_SAMPLES):
            ratio[self._ids[k]] = float(total[k] / n[k] / cruise)
            samples[self._ids[k]] = int(n[k])
        return TrafficObservation(t_s=float(t_s), window_s=self.window_s, edge_ratio=ratio, edge_samples=samples)


def build_observation(
    network: Network,
    tracks: Mapping[str, Sequence[tuple[float, float, float, float, float]]],
    now_s: float,
    window_s: float = OBS_WINDOW_S,
) -> TrafficObservation:
    """The one public builder of ``TrafficObservation`` (the harness and the live service both call it).

    ``tracks`` maps an aircraft id to its recent time-ordered fixes ``(t_s, lat, lon, alt_m, ground_speed_mps)``;
    fixes later than ``now_s`` are ignored, so no future data can leak in. Only the last ``window_s`` seconds count.
    """
    observer = TrafficObserver(network, window_s=window_s)
    for aircraft_id, fixes in tracks.items():
        for t_s, lat, lon, alt_m, ground_speed_mps in fixes:
            if now_s - window_s <= t_s <= now_s:
                observer.add(t_s, aircraft_id, lat, lon, alt_m, ground_speed_mps)
    return observer.observe(now_s)


def eta_row(
    hour: float | None,
    remaining_m: float,
    cv_remaining_s: float,
    speed_mps: float,
    cruise_mps: float,
    nodes_left: int,
    merges_left: int,
    traffic_ahead: float,
    from_rest: bool = False,
    obs: tuple[float, float, int] | None = None,
) -> list[float]:
    """``obs`` = ``TrafficObservation.path_features`` for the path (None: no observation given)."""
    extra_s, slowest, n_edges = obs if obs is not None else (math.nan, math.nan, math.nan)
    values = {
        "hour": math.nan if hour is None else float(hour),
        "remaining_m": remaining_m,
        "cv_remaining_s": cv_remaining_s,
        "speed_mps": speed_mps,
        "speed_ratio": speed_mps / max(1.0, cruise_mps),
        "nodes_left": float(nodes_left),
        "merges_left": float(merges_left),
        "from_rest": 1.0 if from_rest else 0.0,
        "traffic_ahead": traffic_ahead,
        "obs_extra_frac": extra_s / max(1.0, cv_remaining_s),
        "obs_min_ratio": slowest,
        "obs_edges": float(n_edges),
    }
    return [values[f] for f in ETA_FEATURES]


def cv_speed(cruise_mps: float, current_speed_mps: float | None) -> float:
    """The speed ``CVForecaster.predict_eta`` uses: cruise, blended with the observed speed."""
    if current_speed_mps is not None and current_speed_mps > 1.0:
        return 0.5 * (cruise_mps + current_speed_mps)
    return cruise_mps


def eta_query_row(
    network,
    path: list[str],
    hour: float | None,
    traffic_ahead: float,
    current_speed_mps: float | None = None,
    observed: TrafficObservation | None = None,
) -> tuple[list[float], float]:
    """The ETA feature row for a whole-path query, and the speed the CV time assumes.

    One function for serving (``GBMForecaster.predict_eta``) and for training the
    departure samples, so the two cannot drift apart. With no observed speed this is a
    departure query: cruise speed is assumed and ``from_rest`` is set, because the real
    flight then also pays for accelerating from rest, climb-out, speed caps and metering.
    """
    cruise = VEHICLE.cruise_speed_mps
    moving = current_speed_mps is not None and current_speed_mps > 1.0
    speed = cv_speed(cruise, current_speed_mps)
    total_m = network.route_length_m(path)
    merges = sum(network.graph.degree(n) >= 3 for n in path[1:-1])
    row = eta_row(
        hour,
        total_m,
        total_m / max(1.0, speed),
        current_speed_mps if moving else cruise,
        cruise,
        len(path),
        merges,
        traffic_ahead,
        from_rest=not moving,
        obs=observed.path_features(network, path) if observed is not None else None,
    )
    return row, speed
