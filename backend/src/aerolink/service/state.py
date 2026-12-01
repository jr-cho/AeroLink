"""In-memory live state: the latest fix per aircraft, a few minutes of history, and the traffic-state estimator."""

from __future__ import annotations

import time
from collections import OrderedDict, deque
from dataclasses import dataclass, field
from typing import Any

from aerolink.contracts import Telemetry
from aerolink.network import Network
from aerolink.service.planner import distance_m

HISTORY_S = 300  # seconds of fixes kept per aircraft (the observation window is 300 s)
MAX_HDOP = 5.0
GROUND_SPEED_MPS = 1.0  # reporting less than this, level, means sitting on a pad
GROUND_VSPEED_MPS = 0.5


def looks_grounded(msg: Telemetry) -> bool:
    """Motion alone: stationary and level (a hovering aircraft looks the same; the flight status decides too)."""
    return msg.ground_speed_mps < GROUND_SPEED_MPS and abs(msg.vertical_speed_mps or 0.0) < GROUND_VSPEED_MPS


@dataclass
class Track:
    aircraft_id: str
    last: Telemetry
    received: float  # time.monotonic() of the last accepted record
    # (t_s, lat, lon, alt_m, ground_speed_mps) per accepted fix
    history: deque[tuple[float, float, float, float, float]] = field(default_factory=lambda: deque(maxlen=HISTORY_S))

    @property
    def grounded(self) -> bool:
        return looks_grounded(self.last)


class LiveState:
    def __init__(self, dedup_window: int = 20_000):
        self.tracks: dict[str, Track] = {}
        self._seen: OrderedDict[str, None] = OrderedDict()
        self._dedup_window = dedup_window

    def accept(self, msg: Telemetry) -> str | None:
        """Apply one record. Returns None if accepted, else why it was dropped."""
        key = f"{msg.aircraft_id}@{msg.timestamp.isoformat()}"
        if key in self._seen:
            return "duplicate"
        self._seen[key] = None
        if len(self._seen) > self._dedup_window:
            self._seen.popitem(last=False)
        if (msg.fix is not None and msg.fix != "3d") or (msg.hdop is not None and msg.hdop > MAX_HDOP):
            return "poor_fix"
        track = self.tracks.get(msg.aircraft_id)
        if track is not None and msg.timestamp <= track.last.timestamp:
            return "out_of_order"
        if track is None:
            track = self.tracks[msg.aircraft_id] = Track(msg.aircraft_id, msg, time.monotonic())
        track.last, track.received = msg, time.monotonic()
        track.history.append((msg.timestamp.timestamp(), msg.lat, msg.lon, msg.alt_m or 0.0, msg.ground_speed_mps))
        return None

    def drop(self, aircraft_id: str) -> bool:
        return self.tracks.pop(aircraft_id, None) is not None

    def expire(self, ttl_s: float, keep: set[str]) -> list[str]:
        """Forget aircraft silent for longer than ``ttl_s`` (the ones in ``keep``, registered aircraft, stay)."""
        now = time.monotonic()
        gone = [a for a, t in self.tracks.items() if a not in keep and now - t.received > ttl_s]
        for a in gone:
            del self.tracks[a]
        return gone

    def nearby(self, lat: float, lon: float, radius_m: float, exclude: str | None = None) -> list[Track]:
        """Airborne aircraft near a point (parked ones are not traffic)."""
        out = [
            t
            for t in self.tracks.values()
            if t.aircraft_id != exclude and not t.grounded and distance_m(lat, lon, t.last.lat, t.last.lon) <= radius_m
        ]
        return sorted(out, key=lambda t: distance_m(lat, lon, t.last.lat, t.last.lon))


def estimate(network: Network, tracks: list[Track], capacities: dict[str, int]) -> dict[str, Any]:
    """The current traffic state: per node the airborne aircraft nearest to it and their mean ground speed, per
    site the parked aircraft against the pads (occupancy)."""
    nodes = {n: p for n, p in network.nodes.items() if "lat" in p and network.graph.degree(n) > 0}
    count: dict[str, int] = {}
    speed: dict[str, float] = {}
    parked: dict[str, int] = {}
    for t in tracks:
        near = min(nodes, key=lambda n: distance_m(t.last.lat, t.last.lon, nodes[n]["lat"], nodes[n]["lon"]))
        if t.grounded:
            if distance_m(t.last.lat, t.last.lon, nodes[near]["lat"], nodes[near]["lon"]) < 500.0:
                parked[near] = parked.get(near, 0) + 1
            continue
        count[near] = count.get(near, 0) + 1
        speed[near] = speed.get(near, 0.0) + t.last.ground_speed_mps
    return {
        "nodes": [
            {"node": n, "aircraft": c, "avg_speed_mps": round(speed[n] / c, 1)} for n, c in sorted(count.items())
        ],
        "sites": [
            {
                "node": n,
                "parked": c,
                "pads": capacities.get(n, 0),
                "occupancy": round(c / max(1, capacities.get(n, 1)), 2),
            }
            for n, c in sorted(parked.items())
        ],
    }
