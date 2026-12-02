# AeroLink

**AI traffic prediction and route advice for low-altitude air corridors in Florida: a prototype for eVTOL aircraft.**

A pilot picks a destination before departure. AeroLink lists the candidate routes on a map, shows the shortest path next to the one it recommends, and says why. The recommendation uses **AI-predicted arrival times and corridor congestion**, so it can see a developing delay before the aircraft reaches it. On this network the AI has not yet recommended a different route than shortest path in any evaluation scenario (see Results). AeroLink Ops, a dashboard for operations staff, shows live aircraft, current and predicted corridor traffic, and how predictions compare with what happened. Corridors are modeled on FDOT's Aerial Highway Network and connect Tampa, Lakeland, Orlando and Sebring.

> **Prototype · advisory only · not certified · not for flight · not ATC.** AeroLink recommends; it never approves, rejects, holds or controls a flight. The pilot in command decides, and real air traffic control stays by voice radio. It is a simulation-based engineering prototype, not an FAA-approved service, a surveillance system or a collision-avoidance system, and it is not affiliated with the FAA, FDOT or any airport. Commercial and military airspace are no-go constraints.

> **For judges.** Open the site, choose **Ops**, and log in as `Judge`. The password is given out by the team in person and is **never written in this repository**. On `/ops` every demo aircraft shows a QR code: scan one with a phone and the phone becomes that aircraft's pilot dashboard. The 6-minute demo script is in [docs/HACKATHON.md](docs/HACKATHON.md).

| Document | Contents |
|---|---|
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | components, data flow, contracts, API, the model, the route engine, the simulator, storage, access, deployment, limitations |
| [docs/PLAN.md](docs/PLAN.md) | the project plan, milestones, definition of done, decisions and scope changes |
| [docs/HACKATHON.md](docs/HACKATHON.md) | theme fit, demo script, judge access, anticipated questions |
| [docs/DEPLOY.md](docs/DEPLOY.md) | upgrade runbook for the server, real-phone check, backups |
| [docs/IMAGES.md](docs/IMAGES.md) | the two container images |
| [docs/REAL-WORLD.md](docs/REAL-WORLD.md) | what would have to happen before real-world use |
| [contracts/README.md](contracts/README.md) | message contracts v5, including the physical unit's telemetry request |
| [backend/eval-results/README.md](backend/eval-results/README.md) | the committed results and the commands that reproduce them |

---

## How the AI is used

**AI predicts; deterministic code builds and ranks routes.** One LightGBM model (`aerolink-gbm`) predicts how long an aircraft will take to reach each point of a route, with a calibrated p10 to p90 window (MAPIE conformal prediction). Along with the aircraft's own state it takes the **observed** speed of other aircraft on the route's corridors, so it can predict a delay that is developing before the aircraft gets there. The predicted arrival times of all planned flights give a predicted congestion level per corridor and minute. The route engine then ranks each candidate path by

`C = T + λ·P`

where `T` is the predicted travel time (cruise plus predicted pad and junction waits), `P` is the predicted congestion penalty (0 to 1) at the times the aircraft reaches each leg, and `λ` is a fixed weight in seconds per unit of `P`. The same inputs always give the same ranking. Routes are paths in a fixed corridor graph, so the AI changes times and ranking, never the geometry. The baseline it is compared with is plain shortest path (`B0`). If the model cannot be loaded, the service falls back to a constant-velocity forecaster (`cv`) and shows a "degraded" badge.

**In-flight reroute.** While a pilot is flying, the backend checks every 5 s whether a faster path to the same destination leaves the current route at a node still ahead of the aircraft. It scores the rest of the route from the AI's leg times combined with the corridor speeds aircraft are flying right now (per leg, the larger of the two), and offers the best alternative only when it saves at least 2 min and at least 10% of the remaining time. The pilot sees a "Faster route available" popup with **Switch** or **Keep my route** and a dashed route on the map; a declined route is never offered again on that flight. AeroLink suggests, the pilot decides, and durations are shown in whole minutes. Before a flight, the AI sheet also has a **traffic prediction horizon** (Now, 15 min or 30 min; default 15 min) that sets the corridor colors on the map and caps how far ahead the route engine reads its traffic forecast (`traffic_horizon_min`); ETAs are unchanged. While flying, AeroLink chooses the horizon itself.

## Results

All scenarios are **simulated**. On the real corridor network every alternative route is longer than the shortest by more than normal simulated congestion costs, so on ordinary scenarios the AI correctly agrees with shortest path ([PLAN §9](docs/PLAN.md#9-decisions-and-scope-changes-2026-11-30)). The demo scenario `demo_congestion` adds a **synthetic, labeled** slowdown on one corridor that the route engine is not told about; the AI has to infer it from the slow aircraft it observes. Per-scenario results, including where the AI does not help, are in [`backend/eval-results/eval.md`](backend/eval-results/eval.md) (machine-readable: `eval.json`).

| Measurement (harness, `backend/eval-results/eval.md`) | B0 mean / p95 (s) | AI mean / p95 (s) | AI minus B0 (s) |
|---|---|---|---|
| Demo `demo_congestion`, 10 trips (synthetic slowdown) | 2,489.5 / 2,782 | 2,489.5 / 2,782 | +0.0 |
| All 9 scenarios | per scenario in `eval.md` | same as B0 | +0.0 in all 9 |

The AI recommends a different route than shortest path on 0 of the trips in every scenario, the demo included (`eval.md`), so it is equal to shortest path in 9 of 9 scenarios and never better or worse. On this network it does not help on any scenario, including the demo.

> **Note (2026-12-02): the "0 of N trips" figures above were measured before the in-flight reroute feature and the corridor-speed scoring that came with it.** When the slow corridor has been observed, the live route engine can recommend the detour; this was observed on the demo on 2026-12-02. The evaluation has not been re-run, so the table and the claims above still describe the earlier measurement.

**ETA accuracy of the retrained model** (`backend/eval-results/aerolink-gbm.json`, simulated held-out seeds 101 and 102, `cv` as the baseline). In flight (n = 12,057): mean absolute error 62.4 s against 119.8 s for `cv`; p90 absolute error 195.3 s against 284.9 s; p10 to p90 coverage 0.73 against the 0.80 target (`cv` 0.47). At departure (n = 260): mean absolute error 139.4 s against 190.3 s for `cv`; p90 absolute error 301.1 s against 427.7 s; coverage 0.74 against the 0.80 target (`cv` 0.40). Both coverage figures fall short of the 0.80 target. **Demo scenario, measured ETA coverage** (`backend/eval-results/eval.json`, AI, 10 flights on `demo_congestion`): p10 to p90 coverage 0.10, mean absolute error 841.4 s, p90 1,160 s.

Demo origin `ev-lal`, destination `ev-water-st` (scenario `demo_congestion`, seed 61, `backend/eval-results/demo-route.json`). Departure window: no window: the AI never recommends the detour (see `eval.md`); `window_s` is null. `win_threshold_s` (60 s) is only the bar a window would have to clear; with no window there is no route advantage to report.

`backend/eval-results/realdata-e5.2.json` (position forecasts on four held-out days of real flights) was produced before the final retrain and was not re-run; it is not quoted here.

## The two views

| View | Who | What |
|---|---|---|
| **Pilot** `/pilot` (paired by QR) | a pilot on a phone or tablet | "Where to?", route options with ETA window and predicted congestion, **Recommended** and **Shortest path** badges, a cost comparison (`T`, `P`, `λ`, `C`) with a plain-text explanation, a traffic prediction horizon picker (Now / 15 min / 30 min) on the AI sheet, "Use this route", the live flight with a "Faster route available" popup (Switch / Keep my route) when a quicker path opens up, and after landing a result card: predicted against actual arrival, and how long the other route would have taken, clearly labeled as a simulation. Settings, Appearance: Auto follows the clock (night from sunset to sunrise over Central Florida, from the device clock); Day and Night override it |
| **Ops** `/ops` (login) | operations staff, judges | one page: every pairable aircraft with its status, its QR code (show full screen, print label) and a "rotate code" button, plus a small Simulation panel (choose the scenario, **Restart**: every demo aircraft goes back to its home pad) |

The landing page `/` has the two ways in. A pilot needs no account: scanning an aircraft's QR (`https://<site>/device/<id>?code=<code>`) or typing its code pairs the screen with that aircraft. Ops logs in with one of two fixed users, `Admin` or `Judge`. Both views show the advisory line above, and each asks for a one-time acknowledgement of the AI disclaimer.

**Demo aircraft** are simulated aircraft parked at landing sites. When a paired pilot selects a route, the in-process simulator flies that aircraft along it through the same simulated traffic. The scripted traffic does not react to it, so the scenario stays repeatable. A second, simulated flight on the other route gives the result card its comparison. If the pilot accepts an in-flight reroute, the simulated flight leaves its path at the switch node, and the result card compares the landing with the route the pilot was flying before (labeled simulated).

## Quickstart

Prerequisites: Docker with Compose v2 (Docker Desktop or OrbStack), [uv](https://docs.astral.sh/uv/), [`pmtiles`](https://docs.protomaps.com/pmtiles/cli) for the basemap, and Node.js 22 for the web tests.

```bash
scripts/dev-setup.sh              # .env; asks for the Admin and Judge passwords (hidden), stores only their hashes
scripts/basemap.sh                # Florida basemap into basemap/ (about 475 MB, once)
docker compose up -d --build      # backend (API + simulator) and caddy (web app, TLS)
```

`scripts/dev-setup.sh` generates `PAIRING_SECRET`, asks for each Ops password twice with hidden input, hashes it with the backend's own `scrypt` command and writes **only the hash** to `.env`. It never prints `.env` and never stores a password. Open https://localhost (accept the local certificate), choose **Ops**, and log in as `Admin` or `Judge`. `/ops` shows the QR codes.

The compose stack runs the simulator inside the backend (scenario `SIM_SCENARIO`, default `demo_congestion`, at `SIM_SPEED`). `.env.example` documents every variable. To run on a real phone you need HTTPS for the camera: `scripts/phone-https.sh` (Tailscale) and [docs/DEPLOY.md](docs/DEPLOY.md).

## Demo

```bash
scripts/demo.sh                   # start the stack, restart the demo scenario, print the URLs, route and timing
scripts/demo.sh --speed 30        # a faster simulator (default: about 18, from the demo flight's length)
scripts/demo.sh --down            # stop it
scripts/demo.sh --check           # full end-to-end check (two browsers, steps 0 to 8, screenshots)
```

The demo shows the honest outcome: the pilot pairs, requests the destination, sees the options and the cost terms with "AI agrees with shortest path", flies, and gets a result card that compares the flight with the next-best route (labeled simulated). `demo.sh` picks a simulator speed so that the flight lands in about 2.5 minutes (`--speed` overrides it), reads the demo origin, destination, aircraft and departure window from `backend/eval-results/demo-route.json`, asks for the Judge password at the terminal when it needs to restart the scenario, and never stores it. `--check` takes it from `E2E_OPS_PASSWORD` or asks. `scripts/e2e.sh` is the faster smoke test of the real stack (API, WebSockets, pairing, restart). The script for presenting is in [docs/HACKATHON.md](docs/HACKATHON.md).

## Physical unit

One physical unit (an ESP32 with a GNSS receiver) can be registered as a pairable aircraft. Its firmware is not in this repository. Provision it on the running stack (the pairing code and the device token are printed **once**, only their hashes are stored):

```bash
docker compose exec backend python -m aerolink.service.devices provision unit-01 --callsign N123AL
docker compose cp backend:/app/labels ./labels    # the QR label (SVG and PNG), ignored by git
```

The pairing code and QR work like a demo aircraft's. The firmware sends its position with the device token:

```text
POST https://<site>/api/telemetry
Authorization: Bearer <device token>
Content-Type: application/json
```

The body is one telemetry record or an array of 1 to 100; see [contracts/README.md](contracts/README.md#the-physical-units-telemetry-request) for the fields and the responses. `python -m aerolink.sim.post` replays a scenario over the same endpoint as a stand-in.

## Tests

```bash
cd backend && uv sync && uv run ruff check && uv run ruff format --check && uv run ty check && uv run pytest
cd web && npm ci && npm run typecheck && npm run build && npm test && npx playwright install chromium && npm run test:e2e
scripts/e2e.sh                    # the real stack through Caddy with a throwaway Judge login
scripts/demo.sh --check           # the full demo (see above)
```

`npm run test:e2e` runs the web app against mocked APIs. The same commands run in CI (`.github/workflows/ci.yml`), which also checks that the evaluation harness still produces both configs for every committed scenario.

## Repository layout

```text
aerolink/
├── README.md  LICENSE  .env.example
├── compose.yaml  compose.override.example.yaml     # backend + caddy
├── caddy/                                          # Caddyfile and image (serves the built web app)
├── docs/                                           # ARCHITECTURE, PLAN, HACKATHON, DEPLOY, IMAGES, REAL-WORLD
├── contracts/{schemas,examples}/                   # message contracts v5
├── airspace/                                       # the corridor network: sources, build config, central-fl-v1.geojson
├── basemap/                                        # Florida PMTiles, fonts, sprites (gitignored; scripts/basemap.sh)
├── scripts/                                        # dev-setup, basemap, phone-https, e2e, demo
├── backend/
│   ├── src/aerolink/
│   │   ├── service/                                # FastAPI app, ingest, SQLite store, QR pairing, Ops login, sockets
│   │   ├── forecast/  routing/  eval/              # the model, the route engine, the evaluation harness
│   │   ├── sim/                                    # deterministic simulator
│   │   ├── realdata/  airspace/                    # offline: training data, network build
│   │   └── network.py  traffic.py  vehicle.py  contracts.py
│   ├── scenarios/  models/  eval-results/  migrations/  tests/
│   └── data/adsblol/                               # cleaned real-flight segments (ODbL)
└── web/                                            # React + TypeScript + MapLibre: landing, Ops, Pilot
```

## Known limitations

- **No route advantage was shown.** The AI equals shortest path in all nine scenarios, including `demo_congestion` with its labeled slowdown: on this network a detour never paid off, so the AI never recommended one. What it improves is arrival-time prediction (ETA error against the `cv` baseline). The scenario, route and checks stay in place for a network with real alternatives.
- **Everything is simulated.** Traffic, slowdowns, demand and the demo flights are synthetic and labeled. Real helicopter and light-aircraft tracks (adsb.lol) are used offline for training and validation only.
- **Demo flights are one-way.** The scripted traffic never reacts to a demo aircraft, so a demo flight can come closer to scripted aircraft than the simulator's pilots would allow; the demo route and window are chosen from a scan for such cases.
- **Single instance.** One backend process with an in-process simulator and one SQLite file. Ops login sessions are in memory, so a backend restart signs Ops out (paired pilot screens are stored in SQLite).
- **Not built (post-MVP):** load and soak testing, extra security headers, dependency audits, coverage floors, fuzzing and container resource tuning (the scope freeze in [PLAN §9](docs/PLAN.md#9-decisions-and-scope-changes-2026-11-30)); ARM images; a flight-grade safety case ([docs/REAL-WORLD.md](docs/REAL-WORLD.md)).
- **Removed on purpose** and available through the `pre-simplify` git tag: MQTT and the mosquitto broker, live ADS-B, PostgreSQL, the Chronos comparison model, demand forecasting, learned off-route detection, the LLM route summary, clearance notes, medical flights and the old web app. En-route reroutes were removed too and are back since 2026-12-02 as pilot-decided offers ([PLAN §9](docs/PLAN.md#9-decisions-and-scope-changes-2026-11-30)); the pilot accepts or declines, AeroLink never reroutes on its own.

## Data and attribution

- **Flight tracks:** contains data from [adsb.lol](https://www.adsb.lol/docs/open-data/historical/), licensed under the [Open Database License 1.0](https://opendatacommons.org/licenses/odbl/1-0/). Used offline for training and validation; raw data is not redistributed.
- **Airspace:** [FAA Aeronautical Data Delivery Service](https://adds-faa.opendata.arcgis.com/) open data.
- **Highways:** Florida Department of Transportation GIS data.
- **Basemap:** [Protomaps](https://protomaps.com), © OpenStreetMap contributors.

## Path to real-world use

AeroLink is a simulation prototype today, not certified and not for flight. A possible path, each step subject to partners and approvals, is set out in [docs/REAL-WORLD.md](docs/REAL-WORLD.md).

## License

- **Code:** MIT (see [LICENSE](LICENSE)).
- **Data derived from adsb.lol:** ODbL 1.0 (see [backend/data/adsblol/README.md](backend/data/adsblol/README.md)).
- **Map data:** © OpenStreetMap contributors.

## Built for

*Cleared for Takeoff: AI for Florida's Skies.* See [docs/HACKATHON.md](docs/HACKATHON.md).
