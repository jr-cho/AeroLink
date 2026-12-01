"""The advisory-only disclaimer texts, their version and the acknowledgement log.

The wording is a legal requirement (findings A-06, B-03, C-01, C-02): AeroLink is a prototype and advisory only, not
certified, not for flight, not ATC. The user approved minimal edits on 2026-11-30 for the simplified product (no public
traffic feed, no route changes in flight, no overviews): only the sentences about removed features changed.

Both sides acknowledge once: a pilot screen per screen session (``screen_sessions.disclaimer_ack_version``), an Ops
user per login session (kept with the in-memory Ops session). The latest acknowledged version tells a screen whether to
show the notice again.
"""

from __future__ import annotations

import logging

audit = logging.getLogger("aerolink.audit")

BANNER = "Prototype · advisory only · not certified · not for flight · not ATC"
DISCLAIMER_VERSION = "2026-11-30"
DISCLAIMER_PILOT = (
    "AeroLink is a prototype and is advisory only. It is not certified or approved by the FAA, and it is not an air "
    "traffic control service or a collision-avoidance system. Its AI predicts traffic and suggests routes, and it can "
    "be wrong or out of date. Traffic shown is simulated or reported by AeroLink units only and can be incomplete or "
    "delayed, so an empty screen does not mean the sky is empty. You, as pilot in command, remain responsible for the "
    "safe operation of your aircraft: keep looking outside and follow the clearances and instructions ATC gives you "
    "directly. A route recommendation in AeroLink is not a clearance. AeroLink records your aircraft's position and "
    "routes and shows them to AeroLink Ops staff."
)
DISCLAIMER_OPS = (
    "AeroLink is a prototype and is advisory only. It is not an FAA system, and nothing here replaces your approved "
    "displays, procedures or authority. Its AI predicts traffic and may be wrong or out of date. Traffic shown is "
    "simulated or reported by AeroLink units only and can be incomplete or delayed. Nothing AeroLink shows is an ATC "
    "clearance or instruction; use your normal channels. AeroLink records your actions under your username."
)


def disclaimer() -> dict[str, str]:
    return {"version": DISCLAIMER_VERSION, "banner": BANNER, "pilot": DISCLAIMER_PILOT, "ops": DISCLAIMER_OPS}


def record_ack(version: str, *, by: str, aircraft_id: str | None = None) -> None:
    """Log an acknowledgement on the ``audit`` logger (the stored value lives on the session)."""
    audit.info("AI advisory %s acknowledged by %s%s", version, by, f" for {aircraft_id}" if aircraft_id else "")
