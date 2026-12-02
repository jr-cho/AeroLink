# AeroLink architecture

How AeroLink is built, as of the simplified MVP. Overview and quickstart: [README](../README.md). Plan and decisions: [PLAN](PLAN.md). The earlier, larger design (MQTT, live ADS-B, demand forecasting, off-route detection, an LLM summary, PostgreSQL) is not described here; it is reachable through the `pre-simplify` git tag. En-route reroutes were removed in the simplification and came back on 2026-12-02 as pilot-decided offers (section 2a).

AeroLink is **advisory only**: a prototype, not certified, not for flight, not ATC. It never approves, rejects, holds or controls a flight.

## 1. Components

```mermaid
flowchart TD
    SIM["simulator (in process)"] --> ING["ingest"]
    UNIT["physical unit<br/>POST /api/telemetry"] --> ING
    ING --> EST["traffic state estimator<br/>live tracks, observed corridor speeds"]
    EST --> PRED["ETA model (LightGBM)<br/>+ traffic forecast"]
    NET["corridor network<br/>central-fl-v1.geojson"] --> ENG
    PRED --> ENG["route engine<br/>C = T + λP, deterministic"]
    ENG --> API["FastAPI: REST + WebSockets"]
    EST --> API
    PRED --> API
    API --> DB[("SQLite")]
    API --> CADDY["Caddy: TLS, web app, basemap"]
    CADDY --> PILOT["Pilot view (QR-paired)"]
    CADDY --> OPS["Ops view (login): aircraft QR page, simulation restart"]
```

| Piece | Where | Role |
|---|---|---|
| Service | `backend/src/aerolink/service/` | FastAPI app (`app.py`, `api.py`), ingest and shared state (`runtime.py`, `state.py`), planner adapter and model registry (`planner.py`), SQLite (`db.py`, `store.py`), QR pairing (`pairing.py`, `pilot.py`), aircraft registry and device tokens (`devices.py`), Ops login (`auth.py`), disclaimer texts (`disclaimer.py`), WebSockets (`live_ws.py`), the in-process simulator driver (`sim_driver.py`), settings (`settings.py`), a latency benchmark (`bench.py`) |
| Model | `backend/src/aerolink/forecast/` | `interface.py` (the `Forecaster` protocol), `features.py`, `gbm.py` (`aerolink-gbm`), `cv.py` (baseline and fallback), `simdata.py` and `train_gbm.py` (training) |
| Route engine | `backend/src/aerolink/routing/aerolink.py` | candidate paths, cost, ranking |
| Network and traffic | `backend/src/aerolink/network.py`, `traffic.py`, `vehicle.py` | corridor graph, traffic levels from predicted arrivals, the one aircraft's performance |
| Simulator | `backend/src/aerolink/sim/` | deterministic scenarios; `post.py` replays a scenario over HTTP; `demo_flight.py` flies a paired demo aircraft |
| Evaluation | `backend/src/aerolink/eval/` | `harness.py` (B0 against AI), `demo.py` (the demo window) |
| Offline tooling | `backend/src/aerolink/realdata/`, `backend/src/aerolink/airspace/` | real-flight training data (adsb.lol); the network build from FAA and FDOT data. Neither runs in the service. |
| Web | `web/` | one React + TypeScript + MapLibre app: landing page, Ops (Aircraft/QR page and Simulation panel), Pilot |
| Edge | `caddy/` | Caddy serves the built web app and the basemap, proxies `/api`, `/ws`, `/healthz`, `/readyz` to the backend, and does TLS |

## 2. Data flow

1. **Telemetry in.** The simulator thread and a physical unit both end in `Runtime.ingest(records)`: the simulator calls it directly, a unit calls `POST /api/telemetry`. A record is deduplicated, dropped if out of order or if the GNSS fix is poor, and kept as a live track; telemetry is also written to SQLite and purged after `TELEMETRY_RETENTION_DAYS` (7).
2. **Estimate.** `state.py` turns live tracks into the current traffic state: aircraft per node, average speed, site occupancy. A `TrafficObserver` (`forecast/features.py`) keeps the last 5 minutes of position fixes and computes, per corridor edge, how fast aircraft recently flew compared with the nominal cruise speed. The evaluation harness builds this observation from the simulation's telemetry; the service builds it from the live tracks with `build_observation` in `Planner._engine_extras` (`backend/src/aerolink/service/planner.py`) once per request, and passes the same observation to the engine's ranking and to the ETAs shown to the pilot (`backend/tests/test_service_observed.py`).
3. **Predict.** For a route request the engine asks the forecaster for an ETA window for each candidate path (the model sees the observed corridor speeds). The planned flights' predicted arrival times become expected arrivals per node and minute, and so a congestion level (`low`, `moderate`, `heavy`). Every 10 seconds the service refreshes the corridor forecast for the traffic panel.
4. **Rank.** The engine scores each candidate with `C = T + λP` at the times the aircraft would reach each leg, and returns up to three options, ranked, with the shortest path always present and marked.
5. **Show.** Pilot and Ops get REST responses from the same state, and the backend also serves WebSocket snapshots (`/ws/live`; the web app does not use them for Ops now). A flight chosen by a pilot is stored; for a demo aircraft the simulator flies it, and after landing the flight carries its `result`.

### 2a. In-flight reroute

`service/reroute.py`. AeroLink is advisory, so it only offers; the pilot decides.

1. **Advisor loop.** The app runs `check_all` every `CHECK_S` (5 s). For each flying pilot flight with a live track, `find_offer` takes the whole alternative routes that leave the current path at a node still ahead of the aircraft (up to 3 shortest suffixes per node, no repeated node, none the pilot declined).
2. **Scoring.** `Planner.remaining_s` scores the rest of a route from the AI's leg ETAs combined with the corridor speeds aircraft are flying now (`TrafficObservation.edge_ratio`): per leg, the larger of the two times. The best alternative is offered when it saves at least `MIN_SAVING_S` (2 min) and at least `MIN_FRACTION` (10%) of the time left on the current route.
3. **Offer.** `pilot-snapshot.reroute_offer` (`offer_id`, `switch_node`, the whole new `path`, current and offered remaining time, `saving_s`, a `reason` naming the slowest observed corridor, an `explanation`). The offer is cleared when the flight ends or the aircraft passes its switch node, and keeps its id while the same path stays the best.
4. **Decision API.** `POST /api/flights/{id}/reroute` (pilot of that aircraft; body `reroute-decision`). `decline` blocks that path for the flight. `accept` re-checks the aircraft's position against the switch node (`409 offer_expired` if it is behind), builds the new option, and switches the flight; the offer is then cleared.
5. **Simulator switch.** For a demo aircraft, `SimDriver.switch_demo_route` re-flies the simulated flight so that it leaves its path at `switch_node` (one switch per flight; `409` if already switched or passed, `422 route_not_flyable`, `503` if the simulation fails or takes too long).
6. **Result.** After landing, `result.alternative.role` is `original`: the flight is compared with the route flown before the switch (simulated). A unit's guided route simply changes.
7. **Pilot screen.** A "Faster route available" popup (Switch / Keep my route), the offered route as a dashed line on the map, "Advisory only. You decide." Durations are whole minutes.

**Traffic prediction horizon.** `route-request.traffic_horizon_min` (0, 15, 30 or absent) is passed to `AeroLinkAdvisor`; every traffic reading for a time later than `now + horizon` is read at that limit (`clamp_time`). ETAs are not changed. The pilot's AI sheet offers Now / 15 min / 30 min (default 15) before a flight; while flying AeroLink chooses.

**Appearance.** The pilot screen's night mode (`web/src/pilot/night.ts`): Settings, Appearance **Auto** follows the clock, night from sunset to sunrise over Central Florida (sun elevation below -0.833 degrees at 28.3 N, 81.6 W, device clock, re-checked every minute); **Day** and **Night** override it and are remembered per device. Auto does not follow the device's dark-mode setting.

## 3. Contracts v5

JSON Schemas in `contracts/schemas/` are the source of truth; `backend/src/aerolink/contracts.py` (Pydantic) mirrors them and `backend/tests/test_models.py` proves they agree. Messages: `telemetry`, `route-request` (with the optional `traffic_horizon_min`), `route-response`, `route-selection`, `reroute-decision`, `flight`, `traffic`, `live-snapshot`, `pilot-snapshot`. Every message carries `"schema_version": "5.0"`. There is one aircraft type, so no message has a vehicle type. The field meanings, examples, and the physical unit's telemetry request are in [contracts/README.md](../contracts/README.md).

## 4. API

Guards: **open**; **ops** (Ops session cookie); **pilot** (a screen paired with that aircraft); **device** (the aircraft's bearer token). Errors are `{"detail": {"error": "<code>", "message": "<text>"}}`.

| Method and path | Guard | Purpose |
|---|---|---|
| `GET /healthz`, `GET /readyz` | open | liveness; readiness with `forecaster`, `degraded`, model version, simulator state, which Ops users can log in (no secrets) |
| `POST /api/auth/login`, `/logout`; `GET /api/auth/me`; `POST /api/auth/ack` | open / ops | Ops login (`Admin` or `Judge`), who am I, acknowledge the AI disclaimer |
| `GET /api/disclaimer` | open | the advisory texts both views show |
| `POST /api/pair` | open, rate limited | `{aircraft_id, code}` gives a pilot-screen cookie for that aircraft |
| `GET /api/pilot/me`, `POST /api/pilot/logout`, `POST /api/pilot/ack` | pilot | the paired aircraft and its flight; leave; acknowledge |
| `GET /api/network` | ops or pilot | corridors and sites as GeoJSON |
| `POST /api/telemetry` | device | one record or a batch of 1 to 100 for that aircraft; `202` |
| `POST /api/routes` | ops or pilot (own aircraft) | route request gives ranked options with `T`, `P`, `λ`, `C`, ETA window, per-leg congestion and an explanation |
| `POST /api/flights`, `POST /api/flights/{id}/end` | pilot (own aircraft) | choose an option; end the flight |
| `POST /api/flights/{id}/reroute` | pilot (own aircraft) | accept or decline the in-flight reroute offer (`reroute-decision`); the offer itself arrives in `pilot-snapshot.reroute_offer` |
| `GET /api/flights/{id}` | ops or pilot (own aircraft) | status, predicted and live ETA, and after landing the `result` |
| `GET /api/state`, `GET /api/traffic` | ops or pilot | aircraft and flights; corridor levels now, in 15 and in 30 minutes |
| `GET /api/aircraft`, `GET /api/aircraft/{id}/qr`, `POST /api/aircraft/{id}/rotate-code` | ops | pairable aircraft with status; the QR (SVG); a new code (signs the aircraft's screens out) |
| `GET /api/scenarios`, `PUT /api/scenario` | ops | list; switch or restart the simulator scenario |
| `GET /api/eval`, `GET /api/predictions/accuracy` | ops | committed B0 against AI results; live predicted against actual arrivals |
| `WS /ws/live` | ops | snapshots: aircraft, flights, traffic, flight results |
| `WS /ws/pilot` | pilot | own aircraft, nearby traffic, own flight and ETA, congestion on its route, and the in-flight `reroute_offer` |

Sockets send `{type, payload}`: a `snapshot` on connect, every 2 seconds, and at once on a significant change (at most every 0.25 s); a `heartbeat` every 5 seconds. A slow client is dropped; a session that ends closes its socket with code 4401.

## 5. The model

**One model, `aerolink-gbm`** (`forecast/gbm.py`), is a LightGBM ensemble calibrated with MAPIE conformalized quantile regression so that the p10 to p90 window covers about 80% on held-back calibration data. It has two heads, both predicting residuals over the constant-velocity baseline:

- **ETA head** (the one the route engine uses): predicts the ratio of actual to constant-velocity time to reach the destination, so each node's ETA is the constant-velocity time scaled by the prediction. Features (`ETA_FEATURES` in `features.py`): local hour, remaining distance, constant-velocity remaining time, current speed and its ratio to cruise, nodes and merges left, whether it is a departure query, expected traffic ahead, and three **observed-traffic** features (extra time implied by slow edges seen recently, the slowest observed edge's speed ratio, how many edges are observed; missing when nothing is observed).
- **Position head**: where the aircraft will be at 30, 60, 120 and 300 seconds (along-track, cross-track, up), benchmarked on real flights. The route engine does not use it.

**Training** (`python -m aerolink.forecast.train_gbm`): simulated runs of every scenario (seeds 1 to 6; seeds 101 and 102 held out and never trained on) plus real Central Florida helicopter and light-aircraft tracks (adsb.lol, split by day). About half of the simulated runs get a randomized **synthetic** corridor slowdown (not the demo's), so the observed-traffic features are learned from data. Training is reproducible: the manifest in `backend/models/aerolink-gbm/manifest.json` records the command, seeds, data and library versions, and a retrain gave an identical model file. Results: `backend/eval-results/aerolink-gbm.json`.

Metrics from `backend/eval-results/aerolink-gbm.json` (simulated held-out seeds 101 and 102; mean and p90 absolute ETA error in seconds, p10 to p90 coverage against the 0.80 target; `cv` in brackets):

- In flight, pooled (n 12,057): mean 62.4 s (119.8), p90 195.3 s (284.9), coverage 0.73 (0.47).
- In flight, no slowdown (n 8,045): mean 22.8 s (84.5), p90 60.5 s (158.1), coverage 0.82 (0.59).
- In flight, slowdown (n 4,012): mean 141.7 s (190.4), p90 377.7 s (457.6), coverage 0.55 (0.25).
- At departure, pooled (n 260): mean 139.4 s (190.3), p90 301.1 s (427.7), coverage 0.74 (0.40).
- At departure, no slowdown (n 184): mean 79.5 s (107.5), p90 166.5 s (229.0), coverage 0.84 (0.52).
- At departure, slowdown (n 76): mean 284.4 s (390.7), p90 654.5 s (842.7), coverage 0.50 (0.12).

Coverage is below the 0.80 target in every row except in flight without a slowdown (0.82) and at departure without a slowdown (0.84). On slowdown departures the model under-predicts (median signed error +211.6 s).

**Baseline and fallback: `cv`** (`forecast/cv.py`) assumes constant cruise speed with a fixed spread. It is the evaluation baseline for the model and the fallback: if `model.joblib` is missing or corrupt, `ModelRegistry` logs one warning and serves `cv`; responses then carry `degraded: true` and `forecaster: "cv"`, `/readyz` says so, and both views show a badge ("Prediction model unavailable: ranking uses a simple baseline").

## 6. The route engine

`routing/aerolink.py`, class `AeroLinkAdvisor`; pure calculation, no network or database.

- **Candidates.** The k=3 most distinct shortest corridor paths between origin and destination; a path may share at most 70% of its edges with a better one. Candidates that one full battery charge cannot fly (the simulator's energy rule) are dropped.
- **Cost.** `C = T + λP`. `T` is the predicted ETA (from the model) minus the request time, plus predicted pad and junction waits; `P` is the bunching risk (0 to 1) from the traffic forecast at the time the aircraft reaches each node and corridor; `λ` is `AeroLinkConfig.mu_risk_s` (600 s per unit of `P`).
- **Output.** Options ranked by `C`, best first; the first is `is_recommended`. The shortest path is always included and marked `is_shortest`, wherever it ranks. Each option has per-leg `enter_at`, congestion level and expected aircraft, and a template-text explanation built from the cost terms (no LLM). If the recommended route is also the shortest, the pilot screen says "AI agrees with shortest path".
- **Determinism.** The same inputs (network, forecaster, planned flights, observation, time) give the same options; characterization goldens in `backend/tests/characterization/` pin the rankings and the explanation text. The engine never routes outside the committed graph, which is built so that no corridor touches no-go airspace.
- **Traffic horizon.** An optional `traffic_horizon_s` (from `traffic_horizon_min`) caps how far ahead the traffic forecast is read: a reading for a time later than the request time plus the horizon is read at the cap (`clamp_time`). ETAs are not changed.
- **Baseline.** `B0` is plain shortest path (`sim/controller.py`, `ShortestPathAdvisor`). The AI only changes the ranking and the times, not the geometry.

## 7. The corridor network

`airspace/central-fl-v1.geojson` is built offline (`python -m aerolink.airspace.build_network`) from `airspace/network.yaml` (sites and waypoints), FDOT highway centerlines and FAA constraint volumes; the service only loads the committed file (88 features: 43 nodes, 17 corridors, 28 connectors). Corridors sit in a 1,000 to 3,000 ft band. Six eVTOL sites are destinations: Water Street (downtown Tampa, a modeled site), Parramore (downtown Orlando, a modeled site), Orlando Executive, Lakeland Linder, Sebring Regional and SunTrax. Class D airspace is crossed only with ATC coordination, Class B only on designated routes into downtown Tampa and Orlando, and restricted and military airspace never. This is a modelling choice; it does not establish flight safety or regulatory validity.

## 8. The simulator

`backend/src/aerolink/sim/`: a fixed-step, deterministic simulation (`run_simulation`; the same scenario and seed give byte-identical telemetry and events, tested with digests). It models point-mass kinematics along corridors with acceleration limits and wind, a phase-based energy model, landing pads with FIFO queues and stands, the simulated pilots' own following and separation rules, and a checker for invariants. Scenarios are YAML in `backend/scenarios/` (nine; the demo is `demo_congestion`). It **does not model** flight dynamics beyond this, air traffic control, weather beyond a wind field, or any aircraft other than one type. All traffic is synthetic.

- **In process.** The service runs the simulator as a background task that feeds the same ingest as `POST /api/telemetry` (`SIM_ENABLED`, `SIM_SCENARIO`, `SIM_SPEED`). Measured against a separate process posting over HTTP, in-process was not worse, so it stayed (PLAN-Simplify D10).
- **Demo aircraft.** `demo_aircraft: {site: count}` in a scenario parks extra aircraft (`demo-01`, ...) on their own stands; the scripted traffic is byte-identical with or without them. When a paired pilot chooses a route, `sim/demo_flight.py` flies that aircraft one-way through the simulator's own pilot, physics, pad and separation code against the recorded scripted traffic, plus a second flight on the alternative route (for the result card). The scripted traffic never reacts to the demo aircraft, so the scenario stays repeatable; the cost is that scripted aircraft can pass through a position the demo aircraft occupies (counted as `DemoFlight.losses`). A simulation that raises or takes over 10 seconds gives `503 demo_flight_unavailable` and the aircraft stays idle.
- **Slowdowns.** `Scenario.corridor_slowdowns` multiplies aircraft speed on listed corridor edges for a time range. The simulator's physics reads it; the route engine and model never do. It is how the demo scenario creates a developing delay (synthetic, labeled in the scenario file).
- **Replay.** `python -m aerolink.sim.post --url <site> --scenario <name> --speed <n>` posts a scenario's telemetry to `/api/telemetry`, as a hardware stand-in.

## 9. Evaluation

`backend/src/aerolink/eval/harness.py` runs B0 and AI on every scenario and writes `eval.json`, `eval.md`, `demo-prediction-vs-actual.json` and `demo-route.json` to `backend/eval-results/` (commands and file list: [backend/eval-results/README.md](../backend/eval-results/README.md)). It reports the six PLAN M8 metrics and repeatability. A CI check requires both configs for every committed scenario; a test gate (`backend/tests/test_ai_demo_gate.py`) requires that the AI is not worse than B0 in any scenario. Its demo-win checks (the AI recommends a different route inside a departure window and its flight is faster) skip with the recorded reason because `demo-route.json` has no window.

Demo scenario `demo_congestion` (`eval.json`, `eval.md`): B0 and AI both have a door-to-door mean of 2,489.5 s and p95 of 2,782 s (AI minus B0 +0.0 s). Demo window and margin: none (`demo-route.json` `window_s` is null). The AI's recommendation differs from shortest path on 0 of 10 demo trips. Across all nine scenarios the AI agrees with shortest path in every case (equal 9, better 0, worse 0); on the eight unmodified scenarios that is the expected result; the demo, which has a slowdown, also ends with the AI agreeing with shortest path. The AI does not recommend a route that is faster than shortest path in any scenario here; its measured value is ETA accuracy, where `aerolink-gbm` beats the `cv` baseline (figures above).

## 10. Storage

One SQLite file `aerolink.db` (SQLAlchemy Core with `aiosqlite`; WAL, busy timeout 5 s) on the Docker volume `aerolink-data`, at `/app/backend/data`. One Alembic baseline migration (`backend/migrations/versions/0001_baseline.py`) runs at start-up; a test compares it with the models. Tables: `aircraft` (registry, pairing and device-token hashes, code epoch), `screen_sessions` (paired pilot screens), `route_requests`, `planned_flights` and `telemetry`. Ops login sessions, live tracks and forecasts are in memory. Backups: [DEPLOY.md](DEPLOY.md#backups).

## 11. Access

- **Ops** logs in at `/login` as `Admin` or `Judge` (fixed in one place in `service/auth.py`; same access). The passwords exist only as scrypt hashes in `.env` (`OPS_ADMIN_PASSWORD_HASH`, `OPS_JUDGE_PASSWORD_HASH`), written by `scripts/dev-setup.sh`; an empty hash means that user cannot log in. Sessions are random tokens held in memory (only their hash is compared), carried in an HTTP-only, SameSite=Strict, Secure cookie for 12 hours. Wrong logins are rate limited (5 per user and 20 per address per window).
- **Pilot, by QR pairing.** Every pairable aircraft has a 10-character pairing code (demo aircraft: derived from `PAIRING_SECRET`, the id and a rotation counter; a unit: random, stored only as an scrypt hash). The QR holds `https://<site>/device/<id>?code=<code>`; opening it (or typing the code, or using the in-app scanner) calls `POST /api/pair`, which gives that screen its own session cookie for that one aircraft; the code is removed from the address bar. Wrong codes are rate limited (5 per 60 s per aircraft), and a wrong code and an unknown aircraft look the same. Rotating the code signs out all of that aircraft's screens. A screen can only read and act on its own aircraft.
- **Device token.** A physical unit authenticates `POST /api/telemetry` with `Authorization: Bearer <token>`, shown once at provisioning and stored hashed; a token can post only its own aircraft. The simulator replay CLI uses a separate ingest token derived from `PAIRING_SECRET`.
- **Advisory disclaimer.** The persistent line "Prototype · advisory only · not certified · not for flight · not ATC" is on every screen, and each side acknowledges the full AI disclaimer once (Ops per login session, a pilot per paired screen); the texts and version come from `GET /api/disclaimer`.

## 12. Deployment

`compose.yaml` runs two services. **backend** (image `aerolink-backend`): the FastAPI app and the simulator, SQLite on the volume, port 8000 published on the host's loopback only. **caddy** (image `aerolink-caddy`): the built web app baked in, the basemap mounted from `./basemap`, TLS (a local certificate for `localhost`, Let's Encrypt for a real `AEROLINK_DOMAIN`, or plain `:80` behind `tailscale serve`), and the proxy to the backend. Caddy has no login of its own: the backend checks every request. Settings come from `.env` (`.env.example` documents each variable). CI (`.github/workflows/ci.yml`) runs the backend and web tests, checks `docker compose config` and the evaluation harness; `images.yml` builds both images and pushes them to GHCR. Details: [IMAGES.md](IMAGES.md), the upgrade runbook and backups: [DEPLOY.md](DEPLOY.md). The upgrade of the live server is run by the project owner, not by any script.

## 13. Hardening

Scope was frozen at the six items that protect the demo:

| Item | What it does |
|---|---|
| Input validation | telemetry must be inside the network's area (plus 10 km), no older than 5 minutes and not more than 30 seconds ahead, with speed 0 to 150 m/s; route requests to an unknown site, to a non-destination or to the aircraft's own site are `422`; every error has the same JSON shape and an unexpected exception is a `500` with no stack trace in the body |
| No secrets in logs | a test drives login, pairing, token and rotate calls with debug logging and asserts no password, hash, code, token or credential header appears; SQL logging is pinned to warning |
| Restart recovery | at start-up, active simulated and demo flights are ended (reason logged) and demo aircraft return to their home pads; unit flights are kept |
| Demo-flight guard | a failing or slow (over 10 s) demo simulation is a `503`, the aircraft stays idle, and `/readyz` counts failures |
| Response times | tests bound `POST /api/routes` (with the simulator running) and `POST /api/flights` (both demo simulations under 2 s) on a laptop |
| Backups | nightly SQLite online backup, restore steps, and Proxmox snapshots ([DEPLOY.md](DEPLOY.md#backups)) |

Not done, post-MVP backlog: load and soak testing, security headers beyond the basics, dependency audits, coverage floors, fuzzing, container resource tuning.

## 14. Decisions

From [PLAN-Simplify](PLAN.md) and [PLAN §9](PLAN.md#9-decisions-and-scope-changes-2026-11-30):

| # | Decision |
|---|---|
| D1 | One React app (Vite, TypeScript, MapLibre) with Pilot, Ops and a landing page; the old vanilla apps are deleted |
| D2 | No MQTT: telemetry is `POST /api/telemetry` with a device token; live updates are WebSockets |
| D3 | Keep the ETA LightGBM model; congestion derived from predicted arrival times; no en-route reroutes (*superseded 2026-12-02: in-flight reroutes are back as pilot-decided offers, section 2a*); `cv` is baseline and fallback |
| D4 | Own-server deploy: Caddy with TLS (no basic auth), CI image build and push, self-hosted basemap, `scripts/phone-https.sh`; no cloud backups |
| D5 | SQLite on a volume replaces PostgreSQL; the migrations collapse into one baseline |
| D6 | Ops login with two fixed users, `Admin` and `Judge`; scrypt hashes from `.env`, passwords never in the repository |
| D7 | One aircraft type; no medical flights; the model was retrained without the vehicle feature |
| D8 | Simulator trimmed to its core; reroute, medical, suggestion and rogue-aircraft code removed (*superseded 2026-12-02 for reroute: the in-flight reroute offer and the simulator's route switch were added back, section 2a; the rest stays removed*) |
| D9 | Airspace build tooling stays as offline tooling; the service loads only the committed network |
| D10 | Simulator in process by default; an HTTP replay CLI for the real ingest path |
| D11 | Real-flight data stays offline for training and validation; no live ADS-B |
| D12 | Routing methods: `shortest` (B0) and `aerolink` (AI) only |
| D13 | Route explanation is template text from the cost terms; the advisory line and disclaimers stay |
| D14 | The `pre-simplify` tag keeps the removed code |
| D16 | QR pairing is the pilot's way in; demo aircraft are flown by the simulator one-way; one physical unit |
| D17 | Ops is one page: every pairable aircraft's QR (show, print, rotate its code) and a Simulation panel (scenario, Restart) |
| D18 | `/` is a landing page: Pilot or Ops |
| D19 | The new database starts empty on the server; the old data is not migrated |

## 15. Limitations

- The AI's advantage is shown on **one synthetic scenario**, with a labeled slowdown the route engine is not told about. On the other scenarios it agrees with shortest path. See [backend/eval-results/README.md](../backend/eval-results/README.md).
- All traffic is simulated; real tracks are used offline only. The corridor network and sites are modeled (two sites are not yet named by FDOT). No weather, NOTAM or live airspace data.
- A demo flight is one-way and the scripted traffic does not react to it. An accepted reroute switches a demo flight once, at the offered node, and the comparison route is the one flown before the switch.
- The evaluation's "0 of N trips" figures were measured before in-flight reroutes and the corridor-speed scoring; the live route engine can recommend the detour once the slow corridor has been observed, and the evaluation has not been re-run.
- One backend process, one SQLite file, an in-memory Ops session store (a restart signs Ops out). `realdata-e5.2.json` was not re-run after the final retrain.
- Post-MVP, not built: the hardening items listed in section 13, ARM images, and everything in [REAL-WORLD.md](REAL-WORLD.md).
