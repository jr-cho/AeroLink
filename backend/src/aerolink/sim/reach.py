"""Range/energy rules every plan must satisfy: ``battery_soc * range_m`` with the energy toggle off, else the phase-
aware estimate including the reserve and the takeoff/landing allowance."""

from __future__ import annotations

from aerolink.network import Network
from aerolink.sim.state import AircraftState
from aerolink.sim.world_config import EnergyConfig
from aerolink.vehicle import VEHICLE

FIT_EPS_M = 1e-6
ROUTE_RETRY_S = 300.0  # back-off before retrying a failed diversion


def range_left_m(ac: AircraftState) -> float:
    return ac.battery_soc * VEHICLE.range_m


def fits(ac: AircraftState, route_m: float, energy_cfg: EnergyConfig | None = None) -> bool:
    if energy_cfg is None:
        return route_m <= range_left_m(ac) + FIT_EPS_M
    # With the energy model, route length alone is not enough. Callers with the actual path should use
    # ``trip_energy_estimate``. This length-only form applies the same per-metre rate and allowance.
    return route_m * VEHICLE.cruise_soc_per_m + VEHICLE.transition_soc <= ac.battery_soc + FIT_EPS_M


def path_fits(
    network: Network,
    ac: AircraftState,
    path: list[str],
    energy_cfg: EnergyConfig | None = None,
    soc: float | None = None,
) -> bool:
    """The one planning rule for "can ``ac`` fly ``path`` with ``soc`` (default: its current
    charge)". With the energy model the configured reserve must be left on landing; without it,
    the route must fit the range left. Scheduled legs, destination choice, and the pilot all use this,
    so a trip one of them accepts is never refused by another."""
    soc = ac.battery_soc if soc is None else soc
    if energy_cfg is None:
        return network.route_length_m(path) <= soc * VEHICLE.range_m + FIT_EPS_M
    from aerolink.sim.energy import trip_energy_estimate

    trip = trip_energy_estimate(network, path, energy_cfg)
    return trip <= soc - energy_cfg.reserve_soc + 1e-9


def reachable_on_full_charge(
    network: Network, ac: AircraftState, origin: str, destination: str, energy_cfg: EnergyConfig | None = None
) -> bool:
    """Some route ``origin`` -> ``destination`` fits a full battery (the aircraft charges at the pad)."""
    paths = network.shortest_paths(origin, destination, k=1)
    return bool(paths) and path_fits(network, ac, paths[0], energy_cfg, soc=1.0)
