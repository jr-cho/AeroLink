"""Scenario files (PLAN E3.2 loader; E3.4 adds the scenario set).

A scenario YAML is a mapping whose keys are the ``Scenario`` fields; nested
``demand``, ``wind`` and ``telemetry_noise`` mappings map onto their dataclasses.
Unknown keys and out-of-range values are rejected so typos fail loudly.
"""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from aerolink.sim.demand import DemandConfig, parse_schedule
from aerolink.sim.pads import DEFAULT_TURNAROUND_S
from aerolink.sim.telemetry import TelemetryNoise
from aerolink.sim.world_config import (
    BackgroundTrafficConfig,
    CorridorSlowdown,
    EnergyConfig,
    PadBookingConfig,
    SeparationConfig,
    WorldToggles,
)
from aerolink.vehicle import DEFAULT_FLEET_COUNT

REPO_ROOT = Path(__file__).resolve().parents[4]
DEFAULT_NETWORK = REPO_ROOT / "airspace" / "central-fl-v1.geojson"
SCENARIO_DIR = REPO_ROOT / "backend" / "scenarios"


@dataclass(frozen=True)
class WindConfig:
    speed_mps: float = 5.0
    direction_deg: float = 270.0
    gust_fraction: float = 0.2

    def __post_init__(self) -> None:
        if self.speed_mps < 0:
            raise ValueError("wind speed_mps must be non-negative")
        if not 0.0 <= self.gust_fraction <= 1.0:
            raise ValueError("wind gust_fraction must be in [0, 1]")


@dataclass(frozen=True)
class Scenario:
    name: str = "default"
    seed: int = 42
    start_time: str = "2026-11-20T07:00:00-05:00"  # local time drives the diurnal demand
    duration_s: float = 3600.0
    dt_s: float = 1.0
    fleet: dict[str, int] = field(
        default_factory=lambda: {"passenger": DEFAULT_FLEET_COUNT}
    )  # the one aircraft type, under its legacy key
    fleet_staging: dict[str, int] = field(default_factory=dict)  # {site: aircraft based there at t=0}
    # Idle demo aircraft (PLAN-Simplify D16): {site: count} parked at a site, never dispatched by the scripted
    # simulation (no trips, no background movement). Ids: demo-01, demo-02, ... in site order.
    demo_aircraft: dict[str, int] = field(default_factory=dict)
    network_file: str | None = None  # relative to the repo root; default central-fl-v1
    pad_turnaround_time_s: float = DEFAULT_TURNAROUND_S
    pad_capacity: dict[str, int] = field(default_factory=dict)
    stand_capacity: dict[str, int] = field(default_factory=dict)  # default: pads (eVTOL), 1 (helipad)
    max_hold_s: float = 600.0  # holding longer than this triggers a diversion
    cruise_speed_sigma: float = 0.03  # per-leg fractional cruise-speed noise
    route_options: int = 3
    demand: DemandConfig = field(default_factory=DemandConfig)
    wind: WindConfig = field(default_factory=WindConfig)
    telemetry_noise: TelemetryNoise = field(default_factory=TelemetryNoise)
    schedule: list[dict[str, Any]] = field(default_factory=list)
    world: WorldToggles = field(default_factory=WorldToggles)
    separation: SeparationConfig = field(default_factory=SeparationConfig)
    energy: EnergyConfig = field(default_factory=EnergyConfig)
    pad_booking: PadBookingConfig = field(default_factory=PadBookingConfig)
    background_traffic: BackgroundTrafficConfig = field(default_factory=BackgroundTrafficConfig)
    # SYNTHETIC scripted slowdowns on named edges (EPIC-08 P2.1). Physics only: no route engine, planner or feature
    # reads this; a forecaster can learn of a slowdown only from the speeds other aircraft are seen flying.
    corridor_slowdowns: list[CorridorSlowdown] = field(default_factory=list)

    def __post_init__(self) -> None:
        # the simulator reads the slowdowns from its world config: keep that mirror in step with the field
        object.__setattr__(self, "world", dataclasses.replace(self.world, slowdowns=tuple(self.corridor_slowdowns)))
        if self.duration_s <= 0:
            raise ValueError("duration_s must be positive")
        if self.dt_s <= 0:
            raise ValueError("dt_s must be positive")
        if self.pad_turnaround_time_s < 0:
            raise ValueError("pad_turnaround_time_s must be non-negative")
        if self.max_hold_s <= 0:
            raise ValueError("max_hold_s must be positive")
        if not 0.0 <= self.cruise_speed_sigma < 0.5:
            raise ValueError("cruise_speed_sigma must be in [0, 0.5)")
        if self.route_options < 1:
            raise ValueError("route_options must be >= 1")
        unknown = set(self.fleet) - {"passenger"}
        if unknown:
            raise ValueError(f"unknown fleet keys: {sorted(unknown)}")
        if any(v < 0 for v in self.fleet.values()):
            raise ValueError("fleet counts must be non-negative")
        if any(v < 0 for v in self.demo_aircraft.values()):
            raise ValueError("demo_aircraft counts must be non-negative")
        if any(v < 0 for v in self.fleet_staging.values()):
            raise ValueError("fleet_staging counts must be non-negative")
        if sum(self.fleet_staging.values()) > self.fleet.get("passenger", 0):
            raise ValueError("fleet_staging places more aircraft than the passenger fleet has")

    @property
    def network_path(self) -> Path:
        if self.network_file is None:
            return DEFAULT_NETWORK
        p = Path(self.network_file)
        return p if p.is_absolute() else REPO_ROOT / p

    def with_overrides(self, **overrides: Any) -> Scenario:
        return dataclasses.replace(self, **overrides)


_NESTED = {
    "demand": DemandConfig,
    "wind": WindConfig,
    "telemetry_noise": TelemetryNoise,
    "world": WorldToggles,
    "separation": SeparationConfig,
    "energy": EnergyConfig,
    "pad_booking": PadBookingConfig,
    "background_traffic": BackgroundTrafficConfig,
}


def default_scenario() -> Scenario:
    return Scenario()


def scenario_from_dict(data: dict[str, Any], default_name: str = "default") -> Scenario:
    if not isinstance(data, dict):
        raise ValueError("scenario must be a mapping")
    known = {f.name for f in dataclasses.fields(Scenario)}
    unknown = set(data) - known
    if unknown:
        raise ValueError(f"unknown scenario keys: {sorted(unknown)}")
    kwargs: dict[str, Any] = dict(data)
    kwargs.setdefault("name", default_name)
    for key, cls in _NESTED.items():
        if key in kwargs:
            sub = kwargs[key] or {}
            sub_known = {f.name for f in dataclasses.fields(cls)} - {"slowdowns"}
            bad = set(sub) - sub_known
            if bad:
                raise ValueError(f"unknown {key} keys: {sorted(bad)}")
            kwargs[key] = cls(**sub)
    if "schedule" in kwargs:
        kwargs["schedule"] = parse_schedule(kwargs["schedule"] or [])
    if "corridor_slowdowns" in kwargs:
        items = kwargs["corridor_slowdowns"] or []
        sd_known = {f.name for f in dataclasses.fields(CorridorSlowdown)}
        for item in items:
            bad = set(item) - sd_known
            if bad:
                raise ValueError(f"unknown corridor_slowdowns keys: {sorted(bad)}")
        kwargs["corridor_slowdowns"] = [CorridorSlowdown(**item) for item in items]
    if "fleet" in kwargs:
        kwargs["fleet"] = {"passenger": 0, **kwargs["fleet"]}
    return Scenario(**kwargs)


def scenario_to_dict(scenario: Scenario) -> dict[str, Any]:
    data = dataclasses.asdict(scenario)
    data["world"].pop("slowdowns", None)  # the mirror of corridor_slowdowns, not a YAML key
    return data


def load_scenario(path: Path) -> Scenario:
    data = yaml.safe_load(Path(path).read_text()) or {}
    return scenario_from_dict(data, default_name=Path(path).stem)


def save_scenario(scenario: Scenario, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(scenario_to_dict(scenario), sort_keys=False))
