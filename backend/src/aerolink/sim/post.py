"""Replay a scenario's telemetry over HTTP: a hardware stand-in that exercises the real ingest path.

    python -m aerolink.sim.post --url http://localhost:8000 --scenario nominal_day --speed 10 [--token T]
    python -m aerolink.sim.post --url ... --scenario nominal_day --token <unit token> --aircraft unit-01

The scenario runs offline first (the pure ``run_simulation``); its telemetry is posted to ``POST /api/telemetry`` in
batches of up to 100 records, paced to wall clock x ``--speed`` and stamped with the wall-clock time it is sent.

Authentication: ``--token`` is sent as the bearer token. Without ``--aircraft`` the whole scenario is posted, which
needs the simulator ingest token (the default when ``PAIRING_SECRET`` is set in the environment, the same value the
server uses). With ``--aircraft ID`` only one scenario aircraft (the one with the most records, or ``--source``) is
posted, relabelled as ``ID``: that is how a unit's device token is exercised (a token may only post its own aircraft).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path

from aerolink.network import Network
from aerolink.service.api import sim_token
from aerolink.service.sim_driver import build_schedule
from aerolink.sim.runner import run_simulation
from aerolink.sim.scenarios import load_scenario

REPO = Path(__file__).resolve().parents[4]
BATCH = 100
TICK_S = 0.25


def resolve_scenario(spec: str) -> Path:
    p = Path(spec)
    return p if p.exists() else REPO / "backend" / "scenarios" / f"{spec}.yaml"


def records_for(
    scenario_path: Path, seed: int | None, duration_s: float | None, aircraft: str | None, source: str | None
) -> list[tuple[float, dict]]:
    """``[(sim seconds, record)]`` of the offline run, optionally cut to ``duration_s`` and to one aircraft."""
    scenario = load_scenario(scenario_path)
    network = Network.from_geojson(REPO / (scenario.network_file or "airspace/central-fl-v1.geojson"))
    result = run_simulation(network, scenario, seed, None, True)
    rows = [(a.t, a.record) for a in build_schedule(result) if a.kind == "tel" and a.record is not None]
    if duration_s is not None:
        rows = [r for r in rows if r[0] <= duration_s]
    if aircraft is not None:
        counts: dict[str, int] = {}
        for _, r in rows:
            counts[r["aircraft_id"]] = counts.get(r["aircraft_id"], 0) + 1
        src = source or max(counts, key=lambda k: counts[k])
        rows = [(t, dict(r, aircraft_id=aircraft)) for t, r in rows if r["aircraft_id"] == src]
    return rows


async def replay(
    rows: list[tuple[float, dict]],
    post: Callable[[list[dict]], None],
    speed: float,
    start: datetime | None = None,
    sleep: Callable[[float], object] | None = None,
) -> int:
    """Post ``rows`` in batches, paced on the wall clock (``speed`` x). Returns the number of records sent."""
    start = start or datetime.now(UTC)
    t0 = time.monotonic()
    sent, i = 0, 0
    while i < len(rows):
        now_sim = (time.monotonic() - t0) * speed
        batch = []
        while i < len(rows) and rows[i][0] <= now_sim and len(batch) < BATCH:
            t, rec = rows[i]
            stamp = start + timedelta(seconds=t / speed)
            batch.append(dict(rec, timestamp=stamp.isoformat().replace("+00:00", "Z")))
            i += 1
        if batch:
            post(batch)
            sent += len(batch)
        else:
            await asyncio.sleep(TICK_S)
    return sent


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m aerolink.sim.post", description=(__doc__ or "").splitlines()[0])
    ap.add_argument("--url", default="http://localhost:8000")
    ap.add_argument("--scenario", default="nominal_day", help="a scenario name or a path to a .yaml")
    ap.add_argument("--speed", type=float, default=1.0)
    ap.add_argument("--seed", type=int, default=None)
    ap.add_argument(
        "--token", default=os.environ.get("AEROLINK_POST_TOKEN"), help="bearer token (default: simulator token)"
    )
    ap.add_argument("--aircraft", help="post one scenario aircraft relabelled as this id (for a unit's device token)")
    ap.add_argument("--source", help="which scenario aircraft to relabel (default: the one with most records)")
    ap.add_argument("--duration", type=float, help="only the first N simulated seconds")
    a = ap.parse_args(argv)
    token = a.token or sim_token(os.environ.get("PAIRING_SECRET", ""))
    if not token:
        print("error: give --token, or set PAIRING_SECRET for the simulator token", file=sys.stderr)
        return 2
    import httpx

    rows = records_for(resolve_scenario(a.scenario), a.seed, a.duration, a.aircraft, a.source)
    bad = 0
    with httpx.Client(base_url=a.url, timeout=10.0) as client:

        def post(batch: list[dict]) -> None:
            nonlocal bad
            r = client.post("/api/telemetry", content=json.dumps(batch), headers={"Authorization": f"Bearer {token}"})
            if r.status_code != 202:
                bad += 1
                print(f"error: {r.status_code} {r.text[:200]}", file=sys.stderr)
                if bad >= 3:
                    raise SystemExit(1)

        sent = asyncio.run(replay(rows, post, a.speed))
    print(f"posted {sent} records")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
