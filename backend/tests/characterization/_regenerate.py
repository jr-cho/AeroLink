"""Regenerates the fixture and golden files in this folder from today's code (not a test; run by hand).

    cd backend && uv run python tests/characterization/_regenerate.py

Only EPIC-03 (one aircraft type and retrain) or EPIC-08 (lambda/scoring) may regenerate and keep the result,
with old -> new values recorded in the epic report.
"""

import json
import sys

sys.path.insert(0, str(__import__("pathlib").Path(__file__).parent))

from _support import (  # noqa: E402
    FIXTURES,
    GOLDEN,
    PAIRS,
    REPO,
    ai_ranking,
    forecast_for,
    gbm_predictions,
    load_network,
    load_snapshot,
    shortest_golden,
    traffic_levels,
)

from aerolink.sim import load_scenario, run_simulation  # noqa: E402

SNAPSHOT_SCENARIO, SNAPSHOT_SEED, SNAPSHOT_DURATION_S = "i4_peak", 43, 1800.0


def write(path, obj) -> None:
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(obj, indent=1) + "\n")


def main() -> None:
    net = load_network()
    sc = load_scenario(REPO / "backend" / "scenarios" / f"{SNAPSHOT_SCENARIO}.yaml").with_overrides(
        duration_s=SNAPSHOT_DURATION_S
    )
    res = run_simulation(net, sc, seed=SNAPSHOT_SEED, record_truth=False)
    plans = [ac.active_flight for ac in res.final_world.aircraft.values() if ac.active_flight is not None]
    flights = [
        {
            "flight_id": str(p.flight_id),
            "path": p.path,
            "destination_node": p.destination_node,
            "departure_time": p.departure_time,
            "eta_by_node": p.eta_by_node,
        }
        for p in sorted(plans, key=lambda p: str(p.flight_id))
    ]
    write(FIXTURES / "planned_flights.json", {"t_s": SNAPSHOT_DURATION_S, "flights": flights})
    t_s, plans = load_snapshot()
    write(GOLDEN / "shortest_paths.json", shortest_golden(net))
    write(GOLDEN / "ai_ranking.json", {f"{a}>{b}": ai_ranking(net, plans, t_s, a, b) for a, b in PAIRS})
    write(
        GOLDEN / "ai_ranking_default.json",
        {f"{a}>{b}": ai_ranking(net, plans, t_s, a, b, mu_risk_s=None) for a, b in PAIRS},
    )
    write(GOLDEN / "traffic_levels.json", traffic_levels(forecast_for(plans, net), t_s - 600.0, t_s + 2400.0))
    write(GOLDEN / "gbm_predictions.json", {"predictions": gbm_predictions(net)})
    print(f"{len(flights)} planned flights; goldens written to {GOLDEN}")


if __name__ == "__main__":
    main()
