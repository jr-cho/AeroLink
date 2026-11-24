"""Energy model helpers. The model is phase-based: hover/landing drains the most per second, climb is intermediate,
cruise is the most efficient, and headwind adds cruise energy. Only called with the energy toggle on (the toggle off
uses the linear range drain in ``physics.advance``)."""

from __future__ import annotations

from aerolink.network import Network
from aerolink.sim import physics
from aerolink.sim.state import AircraftState, WindField
from aerolink.sim.world_config import EnergyConfig
from aerolink.vehicle import VEHICLE


def trip_energy_estimate(network: Network, path: list[str], energy_cfg: EnergyConfig) -> float:
    """Conservative planning estimate of SOC needed to fly ``path``: cruise distance plus takeoff/climb and
    landing/hover allowances, ignoring energy recovered in descent."""
    length = network.route_length_m(path)
    return length * VEHICLE.cruise_soc_per_m + VEHICLE.transition_soc


def _headwind_multiplier(ac: AircraftState, energy_cfg: EnergyConfig, wind: WindField) -> float:
    """Extra cruise/descent energy factor from headwind along the current leg (1.0 for tailwind)."""
    leg = ac.leg
    if leg is None:
        return 1.0
    course = physics.bearing_deg(
        leg.edge.oriented_geometry(leg.start_node)[0],
        leg.edge.oriented_geometry(leg.start_node)[-1],
    )
    component = wind.along_track_component(course)
    if component >= 0.0:
        return 1.0
    speed = max(leg.planned_speed_mps, 1.0)
    return 1.0 + energy_cfg.headwind_penalty_factor * (-component) / speed


def step_energy_drain(
    ac: AircraftState,
    travel_m: float,
    dt_s: float,
    energy_cfg: EnergyConfig,
    wind: WindField,
) -> float:
    """SOC drain for one simulation step, based on the aircraft's phase."""
    vehicle = VEHICLE
    status = ac.status

    # Hover/landing: stationary or final descent; highest per-second drain.
    if status in ("holding", "landing"):
        return vehicle.hover_soc_per_s * dt_s

    # climb / cruise / descending / fallback
    cruise_drain = travel_m * vehicle.cruise_soc_per_m * _headwind_multiplier(ac, energy_cfg, wind)
    if status == "climbing":
        # Climbing: per-second climb drain on top of horizontal drain.
        return cruise_drain + vehicle.climb_soc_per_s * dt_s
    return cruise_drain


def nearest_alternate_energy(network: Network, ac: AircraftState, energy_cfg: EnergyConfig) -> float:
    """Minimum SOC to reach the nearest alternate site from the position ``ac.distance_along_edge_m`` along ``ac.leg``.
    Only sites an aircraft can be sent to are considered."""
    leg = ac.leg
    if leg is None:
        return float("inf")

    vehicle = VEHICLE
    sites = network.destinations()
    if not sites:
        return float("inf")

    dist_back = ac.distance_along_edge_m
    dist_forward = leg.length_m - ac.distance_along_edge_m
    best = float("inf")

    for site in sites:
        d_start = network.route_distance_m(leg.start_node, site)
        d_end = network.route_distance_m(leg.end_node, site)
        if d_start is None and d_end is None:
            continue
        ground = float("inf")
        if d_start is not None:
            ground = min(ground, dist_back + d_start)
        if d_end is not None:
            ground = min(ground, dist_forward + d_end)
        # Conservative: add full transition allowance for landing (and implicit
        # climb out if the alternate is not the destination).
        energy = ground * vehicle.cruise_soc_per_m + vehicle.transition_soc
        if energy < best:
            best = energy

    return best
