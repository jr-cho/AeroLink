"""The one aircraft type's performance parameters and constraints (PLAN-Simplify D7)."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class VehicleCfg:
    """Static performance parameters of the (single) aircraft type."""

    cruise_speed_mps: float
    range_m: float
    min_cruise_speed_mps: float  # lower bound for arrival metering
    max_cruise_speed_mps: float  # upper bound for arrival metering
    hover_soc_per_s: float  # most energy-intensive phase
    climb_soc_per_s: float  # intermediate energy rate

    @property
    def transition_soc(self) -> float:
        """Energy used for a takeoff/climb and a landing/hover sequence.

        This is a conservative planning allowance; the real model updates SOC
        each simulation step based on actual phase.
        """
        return self.climb_soc_per_s * 60.0 + self.hover_soc_per_s * 40.0

    @property
    def cruise_soc_per_m(self) -> float:
        """Cruise drain calibrated so a max-range trip uses exactly 1.0 SOC
        including the takeoff and landing transitions."""
        return (1.0 - self.transition_soc) / self.range_m


# Range includes reserve and is a planning parameter, not a physical limit; routes longer than
# ``range_m`` are not offered. Values are the former passenger configuration, unchanged.
VEHICLE = VehicleCfg(
    cruise_speed_mps=60.0,
    range_m=160_000.0,
    min_cruise_speed_mps=45.0,
    max_cruise_speed_mps=75.0,
    hover_soc_per_s=0.0008,
    climb_soc_per_s=0.0005,
)

DEFAULT_FLEET_COUNT = 7
