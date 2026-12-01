# AeroLink evaluation: B0 (shortest path) against AI

All scenarios are SYNTHETIC (simulated traffic, not real traffic or real demand). AI = the AeroLink engine with `aerolink-gbm` and the corridor speeds it sees other aircraft flying; lambda = 600 s. Times in seconds. Advisory prototype: not certified, not for flight, not ATC.

| Scenario | Slowdown | Trips | B0 door-to-door mean | AI mean | AI minus B0 | B0 p95 | AI p95 | AI differs from shortest | ETA mean error | ETA p90 | ETA coverage | Repeatable |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| demo_congestion | yes | 10 | 2489.5 | 2489.5 | +0.0 | 2782 | 2782 | 0/10 | 841.4 | 1160 | 0.10 | True |
| fdot_high_peak | no | 34 | 1301.2 | 1301.2 | +0.0 | 2309 | 2309 | 0/59 | 79.6 | 166 | 0.76 | True |
| i4_corridor_rush | no | 18 | 1272.2 | 1272.2 | +0.0 | 1608 | 1608 | 0/30 | 102.3 | 207 | 0.72 | True |
| i4_peak | no | 16 | 1302.3 | 1302.3 | +0.0 | 2356 | 2356 | 0/27 | 81.9 | 141 | 0.88 | True |
| nominal_day | no | 3 | 1503.8 | 1503.8 | +0.0 | 2199 | 2199 | 0/7 | 41.7 | 53 | 1.00 | True |
| orlando_event_egress | no | 23 | 1364.7 | 1364.7 | +0.0 | 1708 | 1708 | 0/25 | 85.8 | 148 | 0.61 | True |
| sebring_race_weekend | no | 26 | 1474.8 | 1474.8 | +0.0 | 2753 | 2753 | 0/33 | 105.2 | 203 | 0.85 | True |
| slow_and_diverted | no | 2 | 1791.2 | 1791.2 | +0.0 | 1996 | 1996 | 0/2 | 204.3 | 211 | 1.00 | True |
| telemetry_dropout | no | 2 | 756.1 | 756.1 | +0.0 | 1269 | 1269 | 0/6 | 15.3 | 22 | 1.00 | True |

## Where the AI helps and where it does not

- **demo_congestion**: AI agrees with shortest path on every departure: no time difference. This is the correct answer here.
- **fdot_high_peak**: AI agrees with shortest path on every departure: no time difference. This is the correct answer here.
- **i4_corridor_rush**: AI agrees with shortest path on every departure: no time difference. This is the correct answer here.
- **i4_peak**: AI agrees with shortest path on every departure: no time difference. This is the correct answer here.
- **nominal_day**: AI agrees with shortest path on every departure: no time difference. This is the correct answer here.
- **orlando_event_egress**: AI agrees with shortest path on every departure: no time difference. This is the correct answer here.
- **sebring_race_weekend**: AI agrees with shortest path on every departure: no time difference. This is the correct answer here.
- **slow_and_diverted**: AI agrees with shortest path on every departure: no time difference. This is the correct answer here.
- **telemetry_dropout**: AI agrees with shortest path on every departure: no time difference. This is the correct answer here.

Across 9 scenarios: AI better in 0, equal in 9, worse in 0.

The AI only changes a route where something makes the shortest route slower than a detour. Here that is the one SYNTHETIC scripted corridor slowdown in `demo_congestion`. On the other scenarios the alternatives are 236 s to 1,391 s longer than the shortest route and the congestion the simulator produces costs far less, so the AI correctly agrees with shortest path; what it adds there is the ETA window (see the ETA columns).

The demo scenario's slowdown is never given to the engine. The model was trained on other, random SYNTHETIC slowdowns: training slowdowns last 20-120 min, random corridors, never the demo's.

**NO WIN on the demo (PLAN M5's critical requirement is not met).** Demo O/D ev-lal to ev-water-st: No route advantage on the demo: the AI recommended a different route than shortest path at 0 of 120 sampled departures, so there is no window where its flight beats the shortest one. The model was trained on random SYNTHETIC slowdowns lasting 20-120 min (random corridors, never the demo's) and predicts less delay from the observed slow aircraft than the demo's slowdown (0.4x for the whole run) really causes, so it keeps recommending the shortest route. The AI is not worse than shortest path anywhere; it just has no route advantage to show here.

Controls on the demo scenario (departure samples where the AI differs from shortest):

- demo_congestion, lambda_0: 0/120, window None
- demo_congestion, no_observations: 0/120, window None
