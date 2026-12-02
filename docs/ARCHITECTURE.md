# AeroLink architecture

This document describes how AeroLink works. For setup, see the [README](../README.md). For the server runbook, see [DEPLOY.md](DEPLOY.md).

AeroLink is advisory only: a prototype, not certified, not for flight, not ATC. It never approves, rejects, holds or controls a flight.

## Components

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
| Simulator | `backend/src/aerolink/sim/` | deterministic scenarios, `post.py` replays a scenario over HTTP, `demo_flight.py` flies a paired demo aircraft |
| Evaluation | `backend/src/aerolink/eval/` | `harness.py` (B0 against AI), `demo.py` (the demo window) |
| Offline tooling | `backend/src/aerolink/realdata/`, `backend/src/aerolink/airspace/` | real-flight training data (adsb.lol) and the network build from FAA and FDOT data. Neither runs in the service. |
| Web | `web/` | one React, TypeScript and MapLibre app with the landing page, Ops (Aircraft/QR page and Simulation panel) and Pilot |
| Edge | `caddy/` | Caddy serves the built web app and the basemap, proxies `/api`, `/ws`, `/healthz` and `/readyz` to the backend, and terminates TLS |

## The two views

| View | Who | What |
|---|---|---|
| Pilot `/pilot`, paired by QR | a pilot on a phone or tablet | Destination picker, route options with ETA window and predicted congestion, the **Recommended** and **Shortest path** badges, a cost comparison (`T`, `P`, `λ`, `C`) with a text explanation, a traffic prediction horizon picker, the live flight with the "Faster route available" popup, and after landing a result card that compares predicted and actual arrival with the other route (labeled simulated). |
| Ops `/ops`, login | operations staff and judges | Every pairable aircraft with its status, its QR code (full screen or printable) and a "rotate code" button, plus a Simulation panel to choose the scenario and restart it. A restart sends every demo aircraft back to its home pad. |

The landing page `/` links to both. A pilot needs no account: scanning an aircraft's QR (`https://<site>/device/<id>?code=<code>`) or typing its code pairs the screen with that aircraft. Ops logs in as `Admin` or `Judge`. Both views show the advisory line and ask for a one-time acknowledgement of the AI disclaimer.

The pilot screen has a night mode (`web/src/pilot/night.ts`). In Settings, Appearance, **Auto** follows the device clock. Night lasts from sunset to sunrise over Central Florida (sun elevation under -0.833 degrees at 28.3 N, 81.6 W). The app re-evaluates it every minute. **Day** and **Night** override Auto and persist per device. Auto ignores the device's dark-mode setting.

## Data flow

1. **Telemetry in.** The simulator thread and a physical unit both end in `Runtime.ingest(records)`. The simulator calls it directly, and a unit calls `POST /api/telemetry`. Ingest removes duplicates, drops out-of-order records and records with a poor GNSS fix, and keeps the rest as a live track. It also writes telemetry to SQLite and deletes rows older than `TELEMETRY_RETENTION_DAYS` (7).
2. **Estimate.** `state.py` turns live tracks into the current traffic state: aircraft per node, average speed and site occupancy. A `TrafficObserver` (`forecast/features.py`) keeps the last 5 minutes of position fixes. Per corridor edge, it computes how fast aircraft recently flew compared with the nominal cruise speed. The evaluation harness builds this observation from the simulation's telemetry. The service builds it from live tracks once per request with `build_observation` in `Planner._engine_extras` (`backend/src/aerolink/service/planner.py`). It passes the same observation to the engine's ranking and to the ETAs shown to the pilot (`backend/tests/test_service_observed.py`).
3. **Predict.** For a route request, the engine asks the forecaster for an ETA window for each candidate path. The model sees the observed corridor speeds. The predicted arrival times of the planned flights become expected arrivals per node and minute, which map to a congestion level (`low`, `moderate`, `heavy`). The service refreshes the corridor forecast every 10 seconds for the traffic panel.
4. **Rank.** The engine scores each candidate with `C = T + λP` at the times the aircraft would reach each leg. It returns up to three ranked options and always includes the shortest path, marked.
5. **Show.** Pilot and Ops get REST responses from the same state. The backend also serves WebSocket snapshots (`/ws/live`, which the web app does not use for Ops). The service stores a flight the pilot chooses. For a demo aircraft, the simulator flies it, and after landing the flight carries its `result`.

## In-flight reroute

`service/reroute.py` offers a faster route during a flight. The pilot decides.

1. **Advisor loop.** The app runs `check_all` every `CHECK_S` (5 s). For each flying pilot flight with a live track, `find_offer` takes the alternative routes. Each one leaves the current path at a node still ahead of the aircraft. It allows up to 3 shortest suffixes per node. It skips repeated nodes and routes the pilot declined.
2. **Scoring.** `Planner.remaining_s` scores the rest of a route from the AI's leg ETAs combined with the corridor speeds aircraft fly now (`TrafficObservation.edge_ratio`). Per leg, it takes the larger of the two times. The advisor offers the best alternative when it saves two things. It must save at least `MIN_SAVING_S` (2 min) and at least `MIN_FRACTION` (10%) of the time left on the current route.
3. **Offer.** The offer arrives as `pilot-snapshot.reroute_offer`. It carries `offer_id`, `switch_node`, the whole new `path`, the current and offered remaining time, and `saving_s`. It also carries a `reason` that names the slowest observed corridor, and an `explanation`. The service clears the offer when the flight ends or the aircraft passes its switch node. The offer keeps its id while the same path stays the best.
4. **Decision API.** `POST /api/flights/{id}/reroute` (the pilot of that aircraft, body `reroute-decision`). `decline` blocks that path for the flight. `accept` compares the aircraft's position with the switch node and answers `409 offer_expired` if the aircraft is past it. Otherwise it builds the new option, switches the flight and clears the offer.
5. **Simulator switch.** For a demo aircraft, `SimDriver.switch_demo_route` flies the simulated flight again so that it leaves its path at `switch_node`. A flight switches once. The call answers `409` if the flight already switched or passed the node, `422 route_not_flyable`, or `503` if the simulation fails or takes too long.
6. **Result.** After landing, `result.alternative.role` is `original`: the service compares the flight with the route flown before the switch (simulated). A unit's guided route simply changes.
7. **Pilot screen.** The screen shows a "Faster route available" popup (**Switch** or **Keep my route**) and the offered route as a dashed line on the map. It also shows the text "Advisory only. You decide." Durations appear in whole minutes.

**Traffic prediction horizon.** `route-request.traffic_horizon_min` (0, 15, 30 or absent) goes to `AeroLinkAdvisor`. The engine reads every traffic value for a time later than `now + horizon` at that limit (`clamp_time`). ETAs do not change. The pilot's AI sheet offers Now, 15 min and 30 min (default 15) before a flight. During a flight, AeroLink chooses the horizon.

## Contracts v5

JSON Schemas in `contracts/schemas/` are the source of truth. `backend/src/aerolink/contracts.py` (Pydantic) mirrors them, and `backend/tests/test_models.py` proves they agree. The messages are `telemetry`, `route-request` (with the optional `traffic_horizon_min`), `route-response`, `route-selection`, `reroute-decision`, `flight`, `traffic`, `live-snapshot` and `pilot-snapshot`. Every message carries `"schema_version": "5.0"`. No message has a vehicle type, because there is one aircraft type. [contracts/README.md](../contracts/README.md) lists the field meanings, the examples and the physical unit's telemetry request.

## API

Guards: **open**, **ops** (Ops session cookie), **pilot** (a screen paired with that aircraft) and **device** (the aircraft's bearer token). Errors have the shape `{"detail": {"error": "<code>", "message": "<text>"}}`.

| Method and path | Guard | Purpose |
|---|---|---|
| `GET /healthz`, `GET /readyz` | open | Liveness. Readiness reports `forecaster`, `degraded`, model version, simulator state and which Ops users can log in (no secrets). |
| `POST /api/auth/login`, `/logout`, `GET /api/auth/me`, `POST /api/auth/ack` | open or ops | Ops login (`Admin` or `Judge`), current user, acknowledge the AI disclaimer. |
| `GET /api/disclaimer` | open | The advisory texts both views show. |
| `POST /api/pair` | open, rate limited | `{aircraft_id, code}` returns a pilot-screen cookie for that aircraft. |
| `GET /api/pilot/me`, `POST /api/pilot/logout`, `POST /api/pilot/ack` | pilot | The paired aircraft and its flight, leave, acknowledge. |
| `GET /api/network` | ops or pilot | Corridors and sites as GeoJSON. |
| `POST /api/telemetry` | device | One record or a batch of 1 to 100 for that aircraft. Answers `202`. |
| `POST /api/routes` | ops or pilot (own aircraft) | A route request returns ranked options with `T`, `P`, `λ`, `C`, ETA window, per-leg congestion and an explanation. |
| `POST /api/flights`, `POST /api/flights/{id}/end` | pilot (own aircraft) | Choose an option, end the flight. |
| `POST /api/flights/{id}/reroute` | pilot (own aircraft) | Accept or decline the reroute offer (`reroute-decision`). The offer itself arrives in `pilot-snapshot.reroute_offer`. |
| `GET /api/flights/{id}` | ops or pilot (own aircraft) | Status, predicted and live ETA, and after landing the `result`. |
| `GET /api/state`, `GET /api/traffic` | ops or pilot | Aircraft and flights, and corridor levels now, in 15 and in 30 minutes. |
| `GET /api/aircraft`, `GET /api/aircraft/{id}/qr`, `POST /api/aircraft/{id}/rotate-code` | ops | Pairable aircraft with status, the QR (SVG), and a new code that signs out the aircraft's screens. |
| `GET /api/scenarios`, `PUT /api/scenario` | ops | List scenarios, switch or restart the simulator scenario. |
| `GET /api/eval`, `GET /api/predictions/accuracy` | ops | Committed B0 against AI results, and live predicted against actual arrivals. |
| `WS /ws/live` | ops | Snapshots of aircraft, flights, traffic and flight results. |
| `WS /ws/pilot` | pilot | Own aircraft, nearby traffic, own flight and ETA, congestion on its route, and the in-flight `reroute_offer`. |

Sockets send `{type, payload}`. A `snapshot` goes out on connect, every 2 seconds, and at once on a significant change (at most every 0.25 s). A `heartbeat` goes out every 5 seconds. The service drops a slow client and closes the socket of an ended session with code 4401.

## The model

**`aerolink-gbm`** (`forecast/gbm.py`) is a LightGBM ensemble. MAPIE conformalized quantile regression calibrates it so that the p10 to p90 window covers about 80% of held-back calibration data. It has two heads, and both predict residuals over the constant-velocity baseline.

- **ETA head.** The route engine uses this head. It predicts the ratio of actual to constant-velocity time to the destination, so each node's ETA is the constant-velocity time scaled by the prediction. Features (`ETA_FEATURES` in `features.py`) are local hour, remaining distance and constant-velocity remaining time. They also include current speed and its ratio to cruise, nodes and merges left, whether the query is a departure, and expected traffic ahead. Three **observed-traffic** features add the extra time implied by slow edges seen recently, the slowest observed edge's speed ratio, and the number of observed edges. They are missing when nothing is observed.
- **Position head.** It predicts where the aircraft will be at 30, 60, 120 and 300 seconds (along-track, cross-track, up) and is benchmarked on real flights. The route engine does not use it.

**Training** (`python -m aerolink.forecast.train_gbm`) uses simulated runs of every scenario (seeds 1 to 6, with seeds 101 and 102 held out). It also uses real Central Florida helicopter and light-aircraft tracks from adsb.lol, split by day. About half of the simulated runs get a randomized synthetic corridor slowdown that differs from the demo's. The model learns the observed-traffic features from these runs. Training is reproducible. `backend/models/aerolink-gbm/manifest.json` records the command, seeds, data and library versions, and a retrain produced an identical model file.

**Baseline and fallback: `cv`** (`forecast/cv.py`) assumes constant cruise speed with a fixed spread. It is the evaluation baseline. If `model.joblib` is missing or corrupt, `ModelRegistry` logs one warning and serves `cv`. Responses then carry `degraded: true` and `forecaster: "cv"`, `/readyz` reports it, and both views show a badge ("Prediction model unavailable: ranking uses a simple baseline").

## The route engine

`routing/aerolink.py`, class `AeroLinkAdvisor`, is pure calculation with no network or database access.

- **Candidates.** The engine takes the 3 most distinct shortest corridor paths between origin and destination. A path may share at most 70% of its edges with a better one. The engine drops candidates that one full battery charge cannot fly (the simulator's energy rule).
- **Cost.** `C = T + λP`. `T` is the model's predicted ETA minus the request time, plus predicted pad and junction waits. `P` is the bunching risk (0 to 1) from the traffic forecast at the time the aircraft reaches each node and corridor. `λ` is `AeroLinkConfig.mu_risk_s` (600 s per unit of `P`).
- **Output.** Options are ranked by `C`, best first, and the first has `is_recommended`. The shortest path is always included and marked `is_shortest`, wherever it ranks. Each option has per-leg `enter_at`, congestion level and expected aircraft, plus a template-text explanation built from the cost terms. If the recommended route is also the shortest, the pilot screen says "AI agrees with shortest path".
- **Determinism.** The same inputs (network, forecaster, planned flights, observation, time) give the same options. Characterization goldens in `backend/tests/characterization/` pin the rankings and the explanation text. The engine never routes outside the committed graph, which is built so that no corridor touches no-go airspace.
- **Baseline.** `B0` is plain shortest path (`sim/controller.py`, `ShortestPathAdvisor`). The AI changes the ranking and the times, never the geometry.

## The corridor network

`airspace/central-fl-v1.geojson` comes from an offline build (`python -m aerolink.airspace.build_network`) of `airspace/network.yaml` (sites and waypoints), FDOT highway centerlines and FAA constraint volumes. The service loads only the committed file, which has 88 features: 43 nodes, 17 corridors and 28 connectors. Corridors sit in a 1,000 to 3,000 ft band.

Six eVTOL sites are destinations: Water Street (downtown Tampa, a modeled site), Parramore (downtown Orlando, a modeled site), Orlando Executive, Lakeland Linder, Sebring Regional and SunTrax. Routes cross Class D airspace only with ATC coordination and Class B only on designated routes into downtown Tampa and Orlando. They never cross restricted or military airspace. This is a modeling choice and does not establish flight safety or regulatory validity.

## The simulator

`backend/src/aerolink/sim/` is a fixed-step, deterministic simulation (`run_simulation`). The same scenario and seed give byte-identical telemetry and events, and tests compare digests. It models point-mass kinematics along corridors with acceleration limits and wind. It also has a phase-based energy model and landing pads with FIFO queues and stands. The simulated pilots follow separation rules, and a checker tests invariants. Scenarios are YAML files in `backend/scenarios/` (nine, and the demo is `demo_congestion`). It does not model flight dynamics beyond this, air traffic control, weather beyond a wind field, or any aircraft other than one type. All traffic is synthetic.

- **In process.** The service runs the simulator as a background task that feeds the same ingest as `POST /api/telemetry` (`SIM_ENABLED`, `SIM_SCENARIO`, `SIM_SPEED`). In a measurement against a separate process that posted over HTTP, the in-process simulator was not worse.
- **Demo aircraft.** `demo_aircraft: {site: count}` in a scenario parks extra aircraft (`demo-01`, ...) on their own stands. The scripted traffic is byte-identical with or without them. When a paired pilot chooses a route, `sim/demo_flight.py` flies that aircraft one-way against the recorded scripted traffic. The flight uses the simulator's own pilot, physics, pad and separation code. A second flight on the alternative route feeds the result card. The scripted traffic never reacts to the demo aircraft, so the scenario stays repeatable. The cost is that a scripted aircraft can pass through a position the demo aircraft occupies, which the simulator counts as `DemoFlight.losses`. A simulation that raises or takes more than 10 seconds gives `503 demo_flight_unavailable`, and the aircraft stays idle.
- **Slowdowns.** `Scenario.corridor_slowdowns` multiplies aircraft speed on listed corridor edges for a time range. Only the simulator's physics reads it. The route engine and the model never do. The demo scenario uses it to create a developing delay (synthetic, labeled in the scenario file).
- **Replay.** `python -m aerolink.sim.post --url <site> --scenario <name> --speed <n>` posts a scenario's telemetry to `/api/telemetry` as a hardware stand-in.

## Evaluation

`backend/src/aerolink/eval/harness.py` runs B0 and the AI on every scenario. It writes `eval.json`, `eval.md`, `demo-prediction-vs-actual.json` and `demo-route.json` to `backend/eval-results/`. The commands and the file list are in [backend/eval-results/README.md](../backend/eval-results/README.md). The harness reports six metrics. They are prediction error, congestion detection, ETA error and window coverage, door-to-door route time, how often the AI differs from shortest path, and repeatability.

A CI step requires both configs for every committed scenario. A test (`backend/tests/test_ai_demo_gate.py`) requires that the AI is never worse than B0 in any scenario. Its demo-win checks skip with the recorded reason, because `demo-route.json` has no departure window.

## Storage

One SQLite file, `aerolink.db`, lives on the Docker volume `aerolink-data` at `/app/backend/data`. The backend uses SQLAlchemy Core with `aiosqlite`, WAL mode and a 5 s busy timeout. One Alembic baseline migration (`backend/migrations/versions/0001_baseline.py`) runs at start-up, and a test compares it with the models. The tables are `aircraft` (registry, pairing and device-token hashes, code epoch), `screen_sessions` (paired pilot screens), `route_requests`, `planned_flights` and `telemetry`. Ops login sessions, live tracks and forecasts stay in memory. For backups, see [DEPLOY.md](DEPLOY.md#backups).

## Access

- **Ops.** Users log in at `/login` as `Admin` or `Judge`. Both have the same access, and `service/auth.py` defines them. The passwords exist only as scrypt hashes in `.env` (`OPS_ADMIN_PASSWORD_HASH`, `OPS_JUDGE_PASSWORD_HASH`), which `scripts/dev-setup.sh` writes. An empty hash means that user cannot log in. A session is a random token held in memory, and the service compares only its hash. The token travels in an HTTP-only, SameSite=Strict, Secure cookie for 12 hours. The service rate limits wrong logins to 5 per user and 20 per address per window.
- **Pilot, by QR pairing.** Every pairable aircraft has a 10-character pairing code. For a demo aircraft, the code derives from `PAIRING_SECRET`, the id and a rotation counter. For a unit, the code is random and stored only as a scrypt hash. The QR holds `https://<site>/device/<id>?code=<code>`. Opening it, typing the code or using the in-app scanner calls `POST /api/pair`, which gives that screen its own session cookie for that one aircraft. The app removes the code from the address bar. The service rate limits wrong codes to 5 per 60 s per aircraft, and a wrong code and an unknown aircraft look the same. Rotating the code signs out all of that aircraft's screens. A screen can read and act on its own aircraft only.
- **Device token.** A physical unit authenticates `POST /api/telemetry` with `Authorization: Bearer <token>`. The service shows the token once at provisioning and stores it hashed. A token can post only its own aircraft. The simulator replay CLI uses a separate ingest token derived from `PAIRING_SECRET`.
- **Advisory disclaimer.** Every screen shows the persistent line "Prototype · advisory only · not certified · not for flight · not ATC". Each side acknowledges the full AI disclaimer once (Ops per login session, a pilot per paired screen). `GET /api/disclaimer` supplies the texts and version.

## Deployment

`compose.yaml` runs two services. **backend** (image `aerolink-backend`) runs the FastAPI app and the simulator with SQLite on the volume. It publishes port 8000 on the host's loopback only. **caddy** (image `aerolink-caddy`) has the built web app baked in and mounts the basemap from `./basemap`. It terminates TLS and proxies to the backend. TLS uses a local certificate for `localhost`, Let's Encrypt for a real `AEROLINK_DOMAIN`, or plain `:80` behind `tailscale serve`. Caddy has no login of its own, and the backend checks every request. `.env` holds the settings, and `.env.example` documents each variable.

CI (`.github/workflows/ci.yml`) runs the backend and web tests and tests `docker compose config` and the evaluation harness. `.github/workflows/images.yml` builds both images and pushes them to GHCR. The runbook, the image details and backups are in [DEPLOY.md](DEPLOY.md).

## Hardening

| Item | What it does |
|---|---|
| Input validation | Telemetry must lie inside the network's area (plus 10 km), be no older than 5 minutes and no more than 30 seconds ahead, with speed 0 to 150 m/s. A route request to an unknown site, a non-destination or the aircraft's own site gets `422`. Every error has the same JSON shape, and an unexpected exception gives a `500` with no stack trace in the body. |
| No secrets in logs | A test drives login, pairing, token and rotate calls with debug logging and asserts that no password, hash, code, token or credential header appears. SQL logging stays at warning. |
| Restart recovery | At start-up, the service ends active simulated and demo flights (with a logged reason) and returns demo aircraft to their home pads. It keeps unit flights. |
| Demo-flight guard | A failing or slow (over 10 s) demo simulation gives a `503`, the aircraft stays idle, and `/readyz` counts failures. |
| Response times | Tests bound `POST /api/routes` (with the simulator running) and `POST /api/flights` (both demo simulations under 2 s) on a laptop. |
| Backups | A nightly SQLite online backup and restore steps ([DEPLOY.md](DEPLOY.md#backups)). |

Not built: load and soak testing, security headers beyond the basics, dependency audits, coverage floors, fuzzing, container resource tuning and ARM images.

## Results

All scenarios are simulated. On the committed corridor network, every alternative route is longer than the shortest path by more than normal simulated congestion costs. On ordinary scenarios the AI therefore agrees with shortest path. The demo scenario `demo_congestion` adds a synthetic, labeled slowdown on one corridor. The route engine is not told about it, so the AI has to infer it from the slow aircraft it observes.

**Route choice** (`backend/eval-results/eval.md`). The AI recommends a different route than shortest path on 0 of the trips in every scenario, the demo included. It equals shortest path in 9 of 9 scenarios (better 0, worse 0). On `demo_congestion` (10 trips), B0 and the AI both have a door-to-door mean of 2,489.5 s and a p95 of 2,782 s. `demo-route.json` has no departure window (`window_s` is null). The harness measured these figures before the in-flight reroute and the corridor-speed scoring that came with it, and nobody has re-run it. The live route engine can recommend the detour once it has observed the slow corridor, and this happened on the demo.

**ETA accuracy** (`backend/eval-results/aerolink-gbm.json`, simulated held-out seeds 101 and 102, `cv` in brackets). The columns are mean and p90 absolute ETA error in seconds, and p10 to p90 coverage against the 0.80 target.

| Case | n | Mean error | p90 error | Coverage |
|---|---|---|---|---|
| In flight, pooled | 12,057 | 62.4 (119.8) | 195.3 (284.9) | 0.73 (0.47) |
| In flight, no slowdown | 8,045 | 22.8 (84.5) | 60.5 (158.1) | 0.82 (0.59) |
| In flight, slowdown | 4,012 | 141.7 (190.4) | 377.7 (457.6) | 0.55 (0.25) |
| At departure, pooled | 260 | 139.4 (190.3) | 301.1 (427.7) | 0.74 (0.40) |
| At departure, no slowdown | 184 | 79.5 (107.5) | 166.5 (229.0) | 0.84 (0.52) |
| At departure, slowdown | 76 | 284.4 (390.7) | 654.5 (842.7) | 0.50 (0.12) |

Coverage falls short of the 0.80 target in four of the six rows. On slowdown departures the model under-predicts, with a median signed error of +211.6 s. On the demo scenario (`backend/eval-results/eval.json`, 10 flights), coverage is 0.10, mean absolute error 841.4 s and p90 1,160 s.

## Design decisions

- One React app (Vite, TypeScript, MapLibre) serves the landing page, Pilot and Ops.
- There is no MQTT. Telemetry arrives by `POST /api/telemetry` with a device token, and live updates use WebSockets.
- SQLite on a volume stores all state. There is one baseline migration.
- One LightGBM ETA model predicts arrival times. The service derives congestion from the predicted arrival times of all planned flights. `cv` is the baseline and the fallback.
- The model also reads the observed speed of other aircraft on a route's corridors, so it can predict a delay that is still developing.
- The route engine is deterministic, and its explanation is template text from the cost terms. No LLM takes part.
- The AI changes times and ranking, never route geometry. The corridor graph is fixed.
- The in-flight reroute is an offer. The pilot accepts or declines, and AeroLink never changes a route on its own.
- Pilots pair by QR code and need no account. Ops has two fixed users, `Admin` and `Judge`, with scrypt hashes in `.env` and no passwords in the repository.
- Demo aircraft are simulated and fly one way. The scripted traffic does not react to them. One physical unit can register as an aircraft.
- The simulator runs inside the backend process. A CLI replays a scenario over HTTP for the real ingest path.
- Real flight data (adsb.lol) stays offline for training and validation. There is no live ADS-B feed.
- There is one aircraft type. No flight is medical or has priority.
- The service deploys as two Docker Compose services on one server, with images built in CI. The airspace build tooling stays offline, and the service loads only the committed network.

## Limitations

- The AI's route advantage is not shown. The committed evaluation finds no scenario where it beats shortest path. Its measured value is ETA accuracy against `cv`.
- All traffic is simulated. The corridor network and two of the sites are modeled. The system has no weather, NOTAM or live airspace data, and no live traffic feed.
- A demo flight is one way, and the scripted traffic does not react to it. An accepted reroute switches a demo flight once.
- The reroute offer does not tell the pilot when the offered route enters different airspace, such as a Class D leg.
- ETA window coverage stays under the 0.80 target in most cases (see Results).
- One backend process and one SQLite file serve everything. The Ops session store is in memory, so a restart signs Ops out.
- Real-world use would need a safety case, named operator accounts and independent validation of the ETA model on real flights. It would need live airspace and weather data, a cybersecurity review and a privacy approach. It would also need site license status from each owner and FCC and Part 15 clearance for any airborne unit. Agreements with the FAA, FDOT and operators would follow. Nobody has done this work.
- The service does not run load and soak tests, dependency audits or fuzzing. The images target `linux/amd64` only.

## Data and attribution

- **Flight tracks.** Contains data from [adsb.lol](https://www.adsb.lol/docs/open-data/historical/), licensed under the [Open Database License 1.0](https://opendatacommons.org/licenses/odbl/1-0/). AeroLink uses it offline for training and validation and does not redistribute raw data.
- **Airspace.** [FAA Aeronautical Data Delivery Service](https://adds-faa.opendata.arcgis.com/) open data.
- **Highways.** Florida Department of Transportation GIS data.
- **Basemap.** [Protomaps](https://protomaps.com), © OpenStreetMap contributors.
- **Licenses.** The code is MIT. Data derived from adsb.lol stays under ODbL 1.0 (see [backend/data/adsblol/README.md](../backend/data/adsblol/README.md)).
