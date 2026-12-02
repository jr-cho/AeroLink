"""Synthetic demand: diurnal trip requests (PLAN E3.2).

Demand data is synthetic (ARCHITECTURE §10): trip requests follow a
non-homogeneous Poisson process with morning and evening peaks.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass

import numpy as np

from aerolink.sim.state import AircraftState

# Schedule entries address the fleet by this name as well as by aircraft id (the scenarios' ``fleet:`` key).
FLEET_SELECTOR = "passenger"


@dataclass(frozen=True)
class ScheduleEntry:
    """One scheduled flight leg.

    ``aircraft`` may be an aircraft id (sim-p01) or ``FLEET_SELECTOR`` (any scripted
    aircraft; idle demo aircraft are never matched).  ``departure_local`` is an ISO time-of-day string
    ``HH:MM:SS``.  ``repeat_every_s`` > 0 turns the entry into a repeating
    shuttle.
    """

    aircraft: str
    origin: str
    destination: str
    departure_local: str
    purpose: str = "passenger"
    repeat_every_s: float | None = None

    def __post_init__(self) -> None:
        if not re.fullmatch(r"\d{2}:\d{2}:\d{2}", self.departure_local):
            raise ValueError("departure_local must be an ISO time-of-day HH:MM:SS")
        if self.repeat_every_s is not None and self.repeat_every_s <= 0:
            raise ValueError("repeat_every_s must be positive")

    @property
    def departure_seconds(self) -> float:
        return _time_to_seconds(self.departure_local)

    def matches_aircraft(self, ac: AircraftState) -> bool:
        if ac.demo:
            return False
        return self.aircraft == ac.aircraft_id or self.aircraft == FLEET_SELECTOR


def _time_to_seconds(t: str) -> float:
    h, m, s = map(int, t.split(":"))
    if not (0 <= h < 24 and 0 <= m < 60 and 0 <= s < 60):
        raise ValueError(f"invalid time {t}")
    return h * 3600.0 + m * 60.0 + s


def _seconds_to_time(seconds: float) -> str:
    seconds = seconds % 86400.0
    h = int(seconds // 3600)
    m = int((seconds % 3600) // 60)
    s = int(seconds % 60)
    return f"{h:02d}:{m:02d}:{s:02d}"


def parse_schedule(raw: list[dict]) -> list[ScheduleEntry]:
    out: list[ScheduleEntry] = []
    for i, item in enumerate(raw):
        if not isinstance(item, dict):
            raise ValueError(f"schedule entry {i} must be a mapping")
        required = {"aircraft", "origin", "destination", "departure_local"}
        missing = required - set(item)
        if missing:
            raise ValueError(f"schedule entry {i} missing {sorted(missing)}")
        unknown = set(item) - required - {"purpose", "repeat_every_s"}
        if unknown:
            raise ValueError(f"schedule entry {i} unknown keys {sorted(unknown)}")
        aircraft = item["aircraft"]
        if not isinstance(aircraft, str):
            raise ValueError(f"schedule entry {i} aircraft must be a string")
        origin = item["origin"]
        destination = item["destination"]
        if not isinstance(origin, str) or not isinstance(destination, str):
            raise ValueError(f"schedule entry {i} origin/destination must be strings")
        repeat = item.get("repeat_every_s")
        if repeat is not None and not isinstance(repeat, (int, float)):
            raise ValueError(f"schedule entry {i} repeat_every_s must be a number")
        out.append(
            ScheduleEntry(
                aircraft=aircraft,
                origin=origin,
                destination=destination,
                departure_local=item["departure_local"],
                purpose=item.get("purpose", "passenger"),
                repeat_every_s=repeat,
            )
        )
    return out


# --------------------------------------------------------------------------- demand config / helpers


@dataclass(frozen=True)
class DemandConfig:
    peak_rate_per_hour: float = 1.5  # trip requests per aircraft per hour at peak
    off_peak_rate_per_hour: float = 0.3
    morning_peak_hour: float = 8.0  # local time
    evening_peak_hour: float = 18.0
    peak_width_h: float = 1.5  # Gaussian sigma of each peak
    return_home_probability: float = 0.6

    def __post_init__(self) -> None:
        if self.peak_rate_per_hour < 0 or self.off_peak_rate_per_hour < 0:
            raise ValueError("demand rates must be non-negative")
        if self.peak_rate_per_hour < self.off_peak_rate_per_hour:
            raise ValueError("peak_rate_per_hour must be >= off_peak_rate_per_hour")
        if self.peak_width_h <= 0:
            raise ValueError("peak_width_h must be positive")
        if not 0.0 <= self.return_home_probability <= 1.0:
            raise ValueError("return_home_probability must be in [0, 1]")


def _hour_distance(a: float, b: float) -> float:
    d = abs(a - b) % 24.0
    return min(d, 24.0 - d)


def diurnal_rate_per_hour(local_hour: float, cfg: DemandConfig) -> float:
    """Trip-request rate at a local hour of day; bounded by [off_peak, peak]."""
    bump = max(
        math.exp(-0.5 * (_hour_distance(local_hour, cfg.morning_peak_hour) / cfg.peak_width_h) ** 2),
        math.exp(-0.5 * (_hour_distance(local_hour, cfg.evening_peak_hour) / cfg.peak_width_h) ** 2),
    )
    return cfg.off_peak_rate_per_hour + (cfg.peak_rate_per_hour - cfg.off_peak_rate_per_hour) * bump


def sample_next_trip_s(
    t_s: float,
    start_local_hour: float,
    rng: np.random.Generator,
    cfg: DemandConfig,
    horizon_s: float = 7 * 86_400.0,
) -> float | None:
    """Next request time after ``t_s`` by thinning (Lewis–Shedler).

    ``start_local_hour`` is the local hour of day at ``t_s == 0``. Returns None if
    no request occurs within ``horizon_s`` (e.g. all rates zero).
    """
    lam_max = cfg.peak_rate_per_hour / 3600.0
    if lam_max <= 0:
        return None
    t = t_s
    while True:
        t += float(rng.exponential(1.0 / lam_max))
        if t - t_s > horizon_s:
            return None
        hour = (start_local_hour + t / 3600.0) % 24.0
        if rng.random() * lam_max <= diurnal_rate_per_hour(hour, cfg) / 3600.0:
            return t
