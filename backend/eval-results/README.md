# Evaluation results

Every number quoted in the README, `docs/ARCHITECTURE.md` and `docs/HACKATHON.md` comes from a file in this directory. The files are written by the commands below, run from `backend/`. Results are reported as measured: no parameter is tuned to favour AeroLink, and where the AI does not help the files say so.

**All scenarios are simulated.** `demo_congestion` contains a **synthetic, labelled** corridor slowdown that the route engine is not told about (the AI has to infer it from the aircraft it observes). The other scenarios have none, and there the AI is expected to agree with shortest path.

On macOS set `OMP_NUM_THREADS=1` for anything that loads the model.

| File | What | Command |
|---|---|---|
| `eval.json`, `eval.md` | B0 (shortest path) against AI (`aerolink-gbm` with observed corridor speeds, `C = T + λP`) on every scenario in `backend/scenarios`, with the six M8 metrics: prediction error, congestion detection, ETA error and window coverage, door-to-door route time, how often the AI's recommendation differs from shortest path, and repeatability (two runs, identical digest). Also the demo controls. `eval.md` is the readable table. | `uv run python -m aerolink.eval.harness --network ../airspace/central-fl-v1.geojson --scenarios scenarios --output-dir eval-results` |
| `demo-route.json` | The demo: origin and destination, the demo aircraft, the departure window (`window_s`, in simulated seconds from the scenario start) in which the AI recommends a different route than shortest path, the two paths, and the simulated one-way flight time on each. `scripts/demo.sh` and the demo end-to-end test read it. | written by the harness above (`--skip-demo` leaves it alone) |
| `demo-prediction-vs-actual.json` | The demo scenario's predicted against actual corridor traffic per minute, and the predicted against actual arrival times. | the harness above |
| `aerolink-gbm.json` | `aerolink-gbm` training report: ETA error and p10 to p90 window coverage in flight and at departure on simulated held-out seeds (against `cv`), and position error and coverage on simulated and real held-out data. The manifest of the model itself is `backend/models/aerolink-gbm/manifest.json`. | `OMP_NUM_THREADS=1 uv run python -m aerolink.forecast.train_gbm --seed 42 --train-seeds 1 2 3 4 5 6 --test-seeds 101 102` (also writes `models/aerolink-gbm/`) |
| `realdata-e5.1.json` | adsb.lol pipeline counts per day: what each filter removed, segments kept. | `uv run python -m aerolink.realdata.fetch --days 14` (the raw days are streamed, never stored) |
| `realdata-e5.2.json` | Position head on four held-out real days: `cv` against `aerolink-gbm`. **Not re-run after the final retrain**, so treat it as a result for the earlier model. | `uv run python -m aerolink.realdata.benchmark --forecasters cv aerolink-gbm` |
| `m4-results.json` | Per-scenario, per-config rows in the older harness format. Kept, not replaced by `eval.json` (EPIC-08 report); `GET /api/eval` still reads it (`service/api.py:486`), and EPIC-04 is to switch `/api/eval` to `eval.json`. Note: the file is missing from the working tree now (git shows it deleted, uncommitted). | the older harness; see `git show pre-simplify:backend/eval-results/README.md` |

## Headlines

- **Demo, B0 against AI** (`eval.md`, `demo_congestion`): both 2,489.5 s door-to-door mean and 2,782 s p95; AI minus B0 +0.0 s. No route win.
- **Recommendation differs from shortest path** (`eval.md`): 0 of the trips in every scenario, the demo included. The AI equals shortest path in all 9 scenarios (better 0, worse 0).
- **Demo window and margin** (`demo-route.json`): none. `window_s` is null: the AI recommended a different route at 0 of 120 sampled departures. The file's `win_threshold_s` (60 s) is only the bar a window would have to clear.
- **Retrained model ETA** (`aerolink-gbm.json`): in flight, mean error 62.4 s against 119.8 s for `cv`, coverage 0.73 against the 0.80 target; at departure, mean error 139.4 s against 190.3 s, coverage 0.74.
- **Demo ETA coverage** (`eval.json`, AI): 0.10 over 10 flights, mean error 841.4 s, p90 1,160 s.

## Notes

- `eval_runs` is not a database table: `/api/eval` serves files from this directory as written.
- The raw adsb.lol days are never committed. The cleaned segments in `backend/data/adsblol/` are a derived database under ODbL; see the README there.
- The results of the removed features (the ablation table B0 to A5, the demand forecaster, off-route detection, the route-summary LLM, Chronos) are no longer in this directory; `git show pre-simplify:backend/eval-results/` has them.
