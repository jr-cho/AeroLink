# Evaluation results

Every number in `docs/ARCHITECTURE.md` comes from a file in this directory. The commands in the following table write the files and run from `backend/`. The files report results as measured. No parameter is tuned to favor AeroLink, and where the AI does not help, the files say so.

**All scenarios are simulated.** `demo_congestion` contains a **synthetic, labeled** corridor slowdown. The route engine is not told about it, so the AI has to infer it from the aircraft it observes. The other scenarios have none, and there the AI should agree with shortest path.

On macOS, set `OMP_NUM_THREADS=1` for any command that loads the model.

| File | What | Command |
|---|---|---|
| `eval.json`, `eval.md` | B0 (shortest path) against AI (`aerolink-gbm` with observed corridor speeds, `C = T + λP`) on every scenario in `backend/scenarios`, with the six M8 metrics: prediction error, congestion detection, ETA error and window coverage, door-to-door route time, how often the AI's recommendation differs from shortest path, and repeatability (two runs, identical digest). Also the demo controls. `eval.md` is the readable table. | `uv run python -m aerolink.eval.harness --network ../airspace/central-fl-v1.geojson --scenarios scenarios --output-dir eval-results` |
| `demo-route.json` | The demo: origin and destination, the demo aircraft, the departure window (`window_s`, in simulated seconds from the scenario start) in which the AI recommends a different route than shortest path, the two paths, and the simulated one-way flight time on each. `scripts/demo.sh` and the demo end-to-end test read it. | written by the harness above (`--skip-demo` leaves it alone) |
| `demo-prediction-vs-actual.json` | The demo scenario's predicted against actual corridor traffic per minute, and the predicted against actual arrival times. | the harness above |
| `aerolink-gbm.json` | `aerolink-gbm` training report: ETA error and p10 to p90 window coverage in flight and at departure on simulated held-out seeds (against `cv`), and position error and coverage on simulated and real held-out data. The manifest of the model itself is `backend/models/aerolink-gbm/manifest.json`. | `OMP_NUM_THREADS=1 uv run python -m aerolink.forecast.train_gbm --seed 42 --train-seeds 1 2 3 4 5 6 --test-seeds 101 102` (also writes `models/aerolink-gbm/`) |

## Headlines

- **Demo, B0 against AI** (`eval.md`, `demo_congestion`): both have a door-to-door mean of 2,489.5 s and a p95 of 2,782 s. AI minus B0 is +0.0 s, so the AI shows no route win.
- **Recommendation differs from shortest path** (`eval.md`): on 0 of the trips in every scenario, the demo included. The AI equals shortest path in all 9 scenarios (better 0, worse 0).
- **Demo window and margin** (`demo-route.json`): none. `window_s` is null, because the AI recommended a different route at 0 of 120 sampled departures. The file's `win_threshold_s` (60 s) is the bar a window would have to clear.
- **ETA accuracy** (`aerolink-gbm.json`): in flight, the mean error is 62.4 s against 119.8 s for `cv`, with coverage 0.73 against the 0.80 target. At departure, the mean error is 139.4 s against 190.3 s, with coverage 0.74.
- **Demo ETA coverage** (`eval.json`, AI): 0.10 over 10 flights, mean error 841.4 s and p90 1,160 s.

The harness measured the route-choice figures before the in-flight reroute feature, and nobody has re-run it.

## Notes

- `eval_runs` is not a database table. `/api/eval` serves files from this directory as written.
- The raw adsb.lol days are never committed. The cleaned segments in `backend/data/adsblol/` are a derived database under ODbL. See the README there.
