"""Fleet creation and home assignment (PLAN E3.2)."""

from __future__ import annotations

import numpy as np

from aerolink.network import Network
from aerolink.sim.pads import has_parking, park
from aerolink.sim.physics import PAD_ALT_M
from aerolink.sim.reach import reachable_on_full_charge
from aerolink.sim.state import AircraftState, PadState, SimPosition
from aerolink.sim.world_config import EnergyConfig
from aerolink.vehicle import DEFAULT_FLEET_COUNT


def pad_position(network: Network, node_id: str) -> SimPosition:
    node = network.nodes[node_id]
    return SimPosition(lat=float(node["lat"]), lon=float(node["lon"]), alt_msl_m=PAD_ALT_M)


def create_fleet(
    network: Network,
    pads: dict[str, PadState],
    rng: np.random.Generator,
    passenger: int = DEFAULT_FLEET_COUNT,
    staged: dict[str, int] | None = None,
) -> dict[str, AircraftState]:
    """Create the scripted fleet parked at home sites, on stands first, then pads, never
    exceeding either.

    Homes are spread round-robin over a seeded permutation of destination sites. Each
    ``staged`` ({site: count}) puts that many aircraft at a site first (an operator
    positioning aircraft for an event); the rest are spread as usual. Aircraft are
    parked in the same order, so an empty ``staged`` changes nothing. Each
    aircraft gets two independent RNG streams (behaviour, telemetry noise)
    spawned from ``rng`` so changing noise settings never changes trajectories.
    """
    if passenger < 0:
        raise ValueError("fleet count must be non-negative")
    root = np.random.SeedSequence(int(rng.integers(0, 2**63 - 1)))
    streams = root.spawn(2 * passenger)
    fleet: dict[str, AircraftState] = {}
    if passenger == 0:
        return fleet
    sites = sorted(network.destinations())
    if not sites:
        raise ValueError("network has no sites an aircraft can be based at")
    order = [sites[i] for i in rng.permutation(len(sites))]
    free = sum(pads[s].free_slots() + pads[s].stands - len(pads[s].stand_occupants) for s in order)
    if free < passenger:
        raise ValueError(f"not enough free pad slots or stands for {passenger} aircraft")
    i = 0
    placed = [site for site in sorted(staged or {}) for _ in range((staged or {})[site])]
    if len(placed) > passenger:
        raise ValueError(f"{len(placed)} staged aircraft but a fleet of {passenger}")
    for k in range(passenger):
        if k < len(placed):
            home = placed[k]
            if home not in pads or not has_parking(pads[home]):
                raise ValueError(f"cannot stage an aircraft at {home}: unknown site or no free pad or stand")
        else:
            while not has_parking(pads[order[i % len(order)]]):
                i += 1
            home = order[i % len(order)]
            i += 1
        aid = f"sim-p{k:02d}"
        on_stand = park(pads[home], aid)
        fleet[aid] = AircraftState(
            aircraft_id=aid,
            home_node=home,
            status="parked",
            current_node=home,
            position=pad_position(network, home),
            on_stand=on_stand,
            rng=np.random.default_rng(streams[2 * k]),
            telemetry_rng=np.random.default_rng(streams[2 * k + 1]),
        )
    return dict(sorted(fleet.items()))


def create_demo_aircraft(
    network: Network,
    pads: dict[str, PadState],
    demo: dict[str, int],
    seed: int,
) -> dict[str, AircraftState]:
    """Idle demo aircraft (PLAN-Simplify D16): ``demo`` is {site: count}. They are parked at their site
    and the scripted simulation never dispatches them (no trips, no background movement).

    They are created **before** the scripted fleet and each demo site gets one extra stand per demo
    aircraft, so the scripted fleet sees exactly the pad slots and stands it would see without them. Their
    RNG streams come from ``seed`` alone and never touch the world's generator. Ids are ``demo-01``,
    ``demo-02``, ... in site order, so a scenario always names the same aircraft.
    """
    if any(n < 0 for n in demo.values()):
        raise ValueError("demo_aircraft counts must be non-negative")
    total = sum(demo.values())
    if total == 0:
        return {}
    streams = np.random.SeedSequence([int(seed), 0xD3A0]).spawn(2 * total)
    out: dict[str, AircraftState] = {}
    k = 0
    for site in sorted(demo):
        if demo[site] == 0:
            continue
        if site not in pads or site not in network.destinations():
            raise ValueError(f"demo_aircraft: {site} is not a site an aircraft can be based at")
        pads[site].stands += demo[site]
        for _ in range(demo[site]):
            aid = f"demo-{k + 1:02d}"
            on_stand = park(pads[site], aid)
            out[aid] = AircraftState(
                aircraft_id=aid,
                home_node=site,
                status="parked",
                current_node=site,
                position=pad_position(network, site),
                on_stand=on_stand,
                rng=np.random.default_rng(streams[2 * k]),
                telemetry_rng=np.random.default_rng(streams[2 * k + 1]),
                demo=True,
            )
            k += 1
    return out


def choose_destination(
    network: Network,
    ac: AircraftState,
    rng: np.random.Generator,
    return_home_probability: float = 0.0,
    energy_cfg: EnergyConfig | None = None,
) -> str | None:
    """A reachable destination other than the current node, or None if there is none.

    Reachable means some route fits a full battery (``reach.reachable_on_full_charge``): an
    operator never books a trip its aircraft can't fly. Whether the *current* charge suffices
    is the pilot's departure check.

    Away from home, the aircraft returns home with ``return_home_probability``
    (if home is reachable; otherwise it picks another destination).
    """
    here = ac.current_node

    def reachable(n: str) -> bool:
        return here is None or reachable_on_full_charge(network, ac, here, n, energy_cfg)

    if here is not None and here != ac.home_node and rng.random() < return_home_probability:
        if reachable(ac.home_node):
            return ac.home_node
    candidates = [n for n in sorted(network.destinations()) if n != here and reachable(n)]
    if not candidates:
        return None
    return candidates[int(rng.integers(len(candidates)))]
