"""Contract-shaped (v5 ``Telemetry``) records with seeded noise and dropout."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

import numpy as np

from aerolink.contracts import SCHEMA_VERSION
from aerolink.sim.state import AircraftState

M_PER_DEG_LAT = 111_320.0


@dataclass(frozen=True)
class TelemetryNoise:
    position_m: float = 5.0  # 1-sigma per horizontal axis
    speed_mps: float = 0.5  # 1-sigma
    dropout_rate: float = 0.0  # probability a record is not delivered

    def __post_init__(self) -> None:
        if self.position_m < 0 or self.speed_mps < 0:
            raise ValueError("noise sigmas must be non-negative")
        if not 0.0 <= self.dropout_rate <= 1.0:
            raise ValueError("dropout_rate must be in [0, 1]")


def seeded_uuid(rng: np.random.Generator) -> UUID:
    """A version-4 UUID drawn from ``rng`` (uuid4() would break reproducibility)."""
    return UUID(bytes=rng.bytes(16), version=4)


def should_emit(ac: AircraftState) -> bool:
    """Telemetry is emitted for airborne aircraft and for idle demo aircraft (which report as parked)."""
    return ac.airborne or ac.demo


def telemetry_record(ac: AircraftState, timestamp: datetime, noise: TelemetryNoise | None = None) -> dict | None:
    """One JSON-ready v5 Telemetry record, or None if not reporting or dropped out.

    All randomness comes from ``ac.telemetry_rng``; a fixed number of draws is
    made per call so dropout does not shift later noise samples. An aircraft
    on its pad reports its pad position at speed 0 (no noise).
    """
    if not should_emit(ac):
        return None
    noise = noise or TelemetryNoise()
    rng = ac.telemetry_rng
    drop_u = rng.random()
    dn, de, dv = rng.normal(0.0, 1.0, size=3)
    if drop_u < noise.dropout_rate:
        return None

    airborne = ac.airborne
    lat = ac.position.lat + (dn * noise.position_m / M_PER_DEG_LAT if airborne else 0.0)
    lon = ac.position.lon + (
        de * noise.position_m / (M_PER_DEG_LAT * math.cos(math.radians(ac.position.lat))) if airborne else 0.0
    )
    speed = min(150.0, max(0.0, ac.velocity_mps + dv * noise.speed_mps)) if airborne else 0.0
    heading = ac.heading_deg % 360.0
    if heading >= 360.0:  # guard float edge case (-1e-17 % 360 == 360.0)
        heading = 0.0
    return {
        "schema_version": SCHEMA_VERSION,
        "aircraft_id": ac.aircraft_id,
        "timestamp": timestamp.isoformat().replace("+00:00", "Z"),
        "lat": lat,
        "lon": lon,
        "alt_m": ac.position.alt_msl_m,
        "heading_deg": heading,
        "ground_speed_mps": speed,
        "vertical_speed_mps": max(-50.0, min(50.0, ac.vertical_speed_mps)),
        "fix": "3d",
        "hdop": 0.9,
    }
