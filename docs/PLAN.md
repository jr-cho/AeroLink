# AeroLink — Project Plan

## 1. Project Overview

AeroLink is an AI-powered low-altitude air traffic prediction and route advisory system for emerging aircraft operations, including electric vertical takeoff and landing (eVTOL) aircraft.

AeroLink helps pilots make better route decisions by predicting traffic congestion along available air corridors and recommending routes based on expected travel conditions.

The system provides **advisory recommendations only**. Pilots retain all operational authority. AeroLink does not provide air traffic control, collision avoidance, autonomous navigation, or flight certification.

> **Decisions made while building the MVP** (2026-11-30) are listed in [§9](#9-decisions-and-scope-changes-2026-11-30).
> Where §9 and an earlier section differ, §9 wins.

### Core Problem

Traditional route planning primarily considers distance and current conditions. It does not adequately account for traffic that may develop during a flight.

AeroLink uses historical and simulated aircraft telemetry to predict near-future traffic conditions, then incorporates those predictions into deterministic route selection.

### Primary Objective

Demonstrate that AI-based traffic prediction can improve route selection compared with conventional shortest-path routing.

### Target Demonstration

1. Aircraft begins transmitting telemetry.
2. Pilot selects destination.
3. AeroLink calculates available routes.
4. AI predicts future traffic conditions.
5. Route engine evaluates routes using predicted traffic.
6. Pilot receives recommended route with estimated travel time and traffic conditions.
7. Monitoring interface displays current and predicted traffic.
8. Actual simulated traffic is compared against predictions.

---

## 2. Project Scope

### MVP Features

| Feature | Description |
|---|---|
| Air corridor network | Represent predefined low-altitude air corridors as a navigable graph. |
| Aircraft telemetry | Receive aircraft position, heading, speed, and timestamp. |
| Traffic simulation | Generate repeatable aircraft traffic scenarios. |
| Traffic prediction | Predict near-future traffic conditions using one machine learning model. |
| Route planning | Calculate valid paths through the corridor network. |
| Route optimization | Rank routes using predicted traffic conditions and travel time. |
| Pilot interface | Display destination, route alternatives, ETAs, and recommendations. |
| Monitoring interface | Display aircraft positions and predicted congestion. |
| Evaluation | Compare AI-assisted routing against conventional shortest-path routing. |

### Explicitly Out of Scope

Do not implement these features during MVP:

- Air traffic control functionality.
- Flight clearance management.
- Pilot-to-ATC messaging.
- Autonomous flight control.
- Collision avoidance or certified separation assurance.
- Multiple aircraft categories and specialized flight behavior.
- Landing pad reservations and scheduling.
- Medical dispatch prioritization.
- Demand forecasting for unscheduled departures.
- Learned off-route detection.
- Large-scale nationwide airspace ingestion.
- Live ADS-B integration as a runtime dependency.
- Multiple machine learning models or model competitions.
- LLM-generated route explanations.
- User accounts, roles, and complex authentication.
- Fleet management and device administration.
- Custom touchscreen hardware.
- Cloud deployment and production infrastructure.

These features may be considered after MVP, but must not delay the core demonstration.

---

## 3. Technical Architecture

### High-Level Architecture

```mermaid
flowchart TD
    A["Aircraft Telemetry"] --> B["Backend API"]
    C["Traffic Simulator"] --> B

    B --> D["Traffic State Estimator"]
    D --> E["AI Traffic Predictor"]
    E --> F["Route Optimization Engine"]

    G["Air Corridor Network"] --> F

    F --> H["Route Recommendations"]
    E --> I["Traffic Predictions"]

    H --> J["Pilot Interface"]
    I --> J
    D --> K["Monitoring Interface"]
    I --> K
```

### Backend Components

**Backend API — Python / FastAPI**

Responsible for:
- Receiving aircraft telemetry.
- Managing simulation scenarios.
- Exposing route-planning endpoints.
- Providing traffic predictions.
- Delivering updates to frontend clients.

**Traffic State Estimator**

Transforms raw telemetry into useful traffic information.

Examples:
- Aircraft count per corridor.
- Aircraft density.
- Average speed.
- Estimated corridor occupancy.
- Historical traffic observations.

**AI Traffic Predictor — LightGBM**

Predicts near-future traffic conditions using current and historical traffic state.

The model should answer:

- Which corridors are likely to become congested?
- How much traffic is expected?
- When is congestion expected to occur?

Start with one model. Use a simple baseline for comparison during evaluation, not as another production model.

**Route Optimization Engine — NetworkX**

Calculates valid routes through the predefined corridor graph.

The engine should:
- Generate candidate routes.
- Estimate travel time.
- Incorporate predicted congestion.
- Rank candidate routes.
- Return recommended route and alternatives.

The route engine remains deterministic. AI supplies predictions; it does not directly control route selection.

### Frontend

**React + MapLibre**

Two primary views:

1. **Pilot View**
   - Select destination.
   - View available routes.
   - Compare ETAs.
   - View predicted traffic.
   - Review recommended route.

2. **Monitoring View**
   - View aircraft positions.
   - View corridor traffic.
   - Display predicted congestion.
   - Compare current and predicted conditions.

Both views belong in one web application.

### Data Storage

Start with the simplest storage solution that meets requirements.

- In-memory storage for simulation state.
- SQLite or PostgreSQL only when persistent storage is needed.
- Historical datasets stored as files for model training and evaluation.

Do not introduce a database architecture before the application requires one.

### Communication

Use:
- REST for commands, configuration, and route requests.
- WebSocket for live telemetry and traffic updates.
- HTTP telemetry ingestion for the initial aircraft integration.

MQTT is optional. Introduce it only if actual hardware communication requirements justify it.

---

## 4. Milestones

## M1 — Project Foundation

**Objective:** Establish project structure, technical contracts, and a minimal executable application.

**Deliverables:**
- Repository structure.
- Backend application.
- Frontend application.
- Shared API contracts.
- Initial corridor network representation.
- Development environment.
- Basic application startup and health checks.

**Completion Criteria:**
- Backend starts successfully.
- Frontend starts successfully.
- Frontend can communicate with backend.
- Backend can load the corridor network.
- Initial API contracts are documented.
- Development environment is reproducible.

## M2 — Airspace Network and Route Planning

**Objective:** Build a functional route planner using a predefined corridor network.

**Deliverables:**
- Geographic corridor representation.
- Graph-based network model.
- Valid origin and destination locations.
- Candidate route generation.
- Distance-based route cost.
- Estimated travel time.
- Route visualization.

**Completion Criteria:**
- System can calculate routes between supported locations.
- Routes follow predefined corridor connections.
- Multiple candidate routes can be generated when available.
- Route distances and estimated travel times are returned.
- Frontend can display candidate routes on a map.
- Conventional shortest-path routing works as a baseline.

**Scope constraint:** Use a limited Central Florida demonstration area. Do not build a complete statewide or national airspace system.

## M3 — Aircraft Telemetry and Traffic Simulation

**Objective:** Create a repeatable source of aircraft telemetry and a representation of current traffic conditions.

**Deliverables:**
- Aircraft telemetry data model.
- Telemetry ingestion endpoint.
- Aircraft state management.
- Basic traffic simulator.
- Configurable traffic scenarios.
- Traffic state estimator.
- Live aircraft visualization.

**Telemetry should include:**
- Aircraft identifier.
- Latitude and longitude.
- Altitude, if available.
- Heading.
- Ground speed.
- Timestamp.

**Completion Criteria:**
- Simulator generates aircraft telemetry.
- Backend receives and processes telemetry.
- Aircraft positions update on frontend map.
- System calculates traffic conditions for each corridor.
- Scenarios can be repeated with consistent results.
- Traffic state is available to the prediction system.

**Scope constraint:** Simulate aircraft movement sufficiently to produce useful traffic data. Do not build a full flight physics simulator.

## M4 — AI Traffic Prediction

**Objective:** Develop and integrate one machine learning model that predicts future traffic conditions.

**Deliverables:**
- Historical and simulated training dataset.
- Feature engineering pipeline.
- Traffic prediction model using LightGBM.
- Model training and evaluation scripts.
- Prediction API.
- Prediction output integrated into traffic state.
- Baseline comparison.

**Model Inputs:**
- Current corridor traffic.
- Recent traffic observations.
- Aircraft count.
- Average aircraft speed.
- Corridor occupancy.
- Time-based features.

**Model Outputs:**
- Predicted corridor traffic.
- Predicted congestion level.
- Prediction horizon.

Start with a short prediction horizon, such as 1–5 minutes. Adjust based on available data and evaluation results.

**Completion Criteria:**
- Model trains reproducibly.
- Model accepts current traffic features.
- Model returns future traffic predictions.
- Predictions are available through backend API.
- Model performance is evaluated against a simple baseline.
- Prediction results can be visualized.
- Model behavior is documented, including known limitations.

**Scope constraint:** One production prediction model. No demand forecasting, Chronos comparisons, learned anomaly detection, or LLM integration.

## M5 — AI-Assisted Route Optimization

**Objective:** Incorporate predicted traffic into deterministic route selection.

**Deliverables:**
- Traffic-aware route cost function.
- Candidate route scoring.
- Predicted congestion penalties.
- Route ranking.
- Recommended route response.
- Comparison against shortest-path routing.

**Route Evaluation**

Each candidate route should be evaluated using:

- Estimated travel time.
- Predicted traffic along the route.
- Expected congestion during aircraft traversal.

A simplified cost function can begin with:

\[
C(R) = T(R) + \lambda P(R)
\]

Where:

- \(C(R)\): Total route cost.
- \(T(R)\): Estimated travel time.
- \(P(R)\): Predicted congestion penalty.
- \(\lambda\): Weight assigned to congestion.

The congestion penalty should account for when the aircraft is expected to reach each corridor, rather than treating current congestion as static throughout the trip.

The route engine must only evaluate routes that satisfy the predefined network constraints. This prototype does not establish flight safety or regulatory validity.

**Completion Criteria:**
- Route engine receives predicted traffic.
- Candidate routes receive deterministic scores.
- Routes are ranked using predicted conditions.
- Pilot receives recommended route and alternatives.
- System can demonstrate a scenario where AI-assisted routing selects a different route than shortest-path routing.
- Recommendation includes enough information to explain why the route was preferred.
- AI-assisted routing is compared against the conventional baseline.

**Critical requirement:** Build at least one repeatable scenario where predicted congestion materially changes the preferred route. If both methods always select the same route, the central project objective has not been demonstrated.

## M6 — Frontend Integration

**Objective:** Deliver a usable pilot interface and traffic monitoring interface.

**Deliverables:**

**Pilot Interface**
- Map display.
- Origin and destination selection.
- Route alternatives.
- Estimated travel times.
- Predicted traffic conditions.
- Recommended route.
- Route comparison.

**Monitoring Interface**
- Live aircraft positions.
- Corridor traffic conditions.
- Predicted congestion visualization.
- Current versus predicted traffic information.
- Simulation scenario controls.

**Completion Criteria:**
- Pilot can request a route.
- Pilot can compare route alternatives.
- Recommended route is visually distinguishable.
- Predicted congestion is visible on the map.
- Monitoring interface updates as telemetry changes.
- Both interfaces use the same backend data.
- Complete workflow works without manual API interaction.

**Scope constraint:** Two views, one application. No separate operator platform or complex user-management system.

## M7 — Aircraft Device Integration

**Objective:** Connect a physical aircraft telemetry device to AeroLink.

**This milestone is optional for demonstrating the core software MVP.**

**Deliverables:**
- ESP32-based telemetry device.
- GNSS receiver integration.
- Device identification.
- Network connectivity.
- Telemetry transmission.
- Backend device ingestion.
- QR-based device pairing, if required by the pilot workflow.

**Device Responsibilities:**
- Obtain GPS position.
- Collect basic telemetry.
- Transmit telemetry to AeroLink.
- Report connectivity status.

The device does not perform route planning, AI inference, or navigation.

The pilot uses an existing phone, tablet, or aircraft display. The ESP32 does not need an integrated screen.

**Completion Criteria:**
- Device obtains a valid GPS position.
- Device transmits telemetry.
- Backend receives device telemetry.
- Aircraft appears on frontend map.
- Device can be associated with a pilot session.
- Simulator remains available as a fallback.

## M8 — Evaluation and Demonstration

**Objective:** Validate the core capability and prepare a reliable demonstration.

**Deliverables:**
- Repeatable demonstration scenario.
- Baseline routing results.
- AI-assisted routing results.
- Prediction accuracy evaluation.
- Route recommendation evaluation.
- Prediction-versus-actual visualization.
- Final architecture documentation.
- Demonstration instructions.
- Known limitations and safety disclaimer.

**Evaluation Metrics:**

| Metric | Purpose |
|---|---|
| Prediction error | Measure accuracy of predicted traffic conditions. |
| Congestion detection | Determine whether future congestion is identified. |
| ETA error | Measure estimated versus actual travel time. |
| Route travel time | Compare AI-assisted routing against baseline. |
| Recommendation frequency | Determine how often predictions change route selection. |
| Scenario repeatability | Ensure results can be reproduced. |

**Completion Criteria:**
- Demonstration works from startup to completion.
- Baseline and AI-assisted routes can be compared.
- At least one scenario demonstrates a meaningful routing improvement.
- Prediction results can be compared against actual simulated outcomes.
- Results are reproducible.
- Limitations are clearly documented.
- No unsupported flight-safety claims are made.

---

## 5. Final Demonstration Workflow

The demonstration should communicate one idea: **predicting traffic before it develops can improve route recommendations.**

```mermaid
flowchart TD
    A["Start AeroLink"] --> B["Aircraft Telemetry Begins"]
    B --> C["Pilot Selects Destination"]
    C --> D["Generate Candidate Routes"]

    D --> E["Calculate Shortest Path"]
    D --> F["Predict Future Traffic"]

    F --> G["Score Routes Using Predicted Traffic"]
    G --> H["Recommend Best Route"]

    E --> I["Compare Baseline and AI Route"]
    H --> I

    I --> J["Display Routes and Predicted Congestion"]
    J --> K["Simulate Aircraft Movement"]
    K --> L["Compare Prediction Against Actual Traffic"]
```

### Demonstration Success

The audience should see:

1. Conventional routing selects the shortest route.
2. Simulated traffic begins building along that route.
3. AI predicts the developing congestion.
4. Route engine recommends an alternative.
5. The aircraft follows the recommended route in simulation.
6. Actual results are compared against the prediction and baseline.

The demonstration must show measurable value from AI, not merely display an AI-generated recommendation.

---

## 6. Technology Stack

| Component | Technology | Responsibility |
|---|---|---|
| Backend | Python + FastAPI | API and application logic |
| Machine Learning | LightGBM | Traffic prediction |
| Route Planning | NetworkX | Graph routing and route scoring |
| Geospatial Processing | Shapely | Geographic calculations |
| Frontend | React + TypeScript | User interface |
| Mapping | MapLibre | Geographic visualization |
| Live Updates | WebSocket | Telemetry and prediction updates |
| Simulation | Python | Repeatable aircraft traffic |
| Database | SQLite or PostgreSQL | Optional persistent storage |
| Hardware | ESP32 + GNSS | Optional physical telemetry |
| Deployment | Docker Compose | Local application deployment |

Avoid adding technologies without a clear requirement. The MVP should remain straightforward to build, run, test, and demonstrate.

---

## 7. Development Principles

1. **One core capability:** Predict traffic and improve route recommendations.
2. **AI has a defined responsibility:** Predict future traffic. Deterministic software handles route selection.
3. **Keep simulation repeatable:** Use controlled scenarios for testing and demonstrations.
4. **Build around measurable results:** Compare AI-assisted routing against conventional routing.
5. **Keep hardware separate:** Software MVP must work without physical devices.
6. **Avoid premature infrastructure:** No complex cloud deployment, distributed services, or unnecessary messaging infrastructure.
7. **Preserve safety boundaries:** Recommendations are advisory, not flight authorization or collision avoidance.
8. **Do not expand scope during milestones:** New features require a clear reason and must not compromise MVP completion.

---

## 8. MVP Definition of Done

AeroLink MVP is complete when:

- [x] Aircraft telemetry can enter the system. *Evidence: `POST /api/telemetry` (`backend/tests/test_service_access.py`, `test_service_api.py`), `scripts/e2e.sh` 34/34, demo test step 1.*
- [x] A predefined corridor network supports route calculation. *Evidence: `airspace/central-fl-v1.geojson`, `POST /api/routes` tests, demo test steps 2 and 3.*
- [x] Traffic simulator produces repeatable aircraft movement. *Evidence: sim digest tests (`test_sim_golden`), `repeatable: true` per scenario in `backend/eval-results/eval.json`.*
- [x] Backend estimates current corridor traffic. *Evidence: `service/state.py`, `GET /api/state` and `/api/traffic`, demo test steps 1 and 5.*
- [x] LightGBM predicts near-future traffic. *Evidence: `aerolink-gbm` predicts arrival times; corridor congestion is derived from them (PLAN section 9). Metrics in `backend/eval-results/aerolink-gbm.json`; traffic forecast in `GET /api/traffic`.*
- [x] Route engine incorporates predicted traffic into route ranking. *Evidence: `C = T + λP` in `routing/aerolink.py`; ranking goldens in `backend/tests/characterization/`; the live observation in `backend/tests/test_service_observed.py`.*
- [x] Pilot interface displays route recommendations. *Evidence: demo test steps 2, 3 and 6 (screenshots `.work/e2e-results/EPIC-10/`).*
- [ ] Monitoring interface displays current and predicted traffic. **Removed by decision (2026-12-01, §9):** the product is pilot-first; Ops is cut to the Aircraft/QR page and the scenario controls. Predicted traffic is shown to pilots (congestion per route and segment) instead.
- [ ] AI-assisted routing can demonstrate a meaningful improvement over shortest-path routing. **NOT MET (M5 critical requirement).** *The final evaluation found no route advantage: the AI equals shortest path in all nine scenarios, the demo included, because on this network every alternative is much longer and a detour never paid off (`backend/eval-results/eval.md`, `demo-route.json` `window_s` null). Its measured value is better ETA prediction than the baseline. A network with real alternatives is needed.*
- [x] Prediction and routing performance are evaluated. *Evidence: `backend/eval-results/eval.json`, `eval.md`, `aerolink-gbm.json`, produced by `python -m aerolink.eval.harness` and `train_gbm`.*
- [x] Full demonstration works without manual intervention. *Evidence: `scripts/demo.sh --check --throwaway` passed twice from a clean state (9 steps, no manual API calls; honest no-advantage outcome).*

**Final Product Definition:**

AeroLink is a low-altitude traffic prediction and route advisory prototype that uses machine learning to anticipate corridor congestion and deterministic route optimization to recommend better routes to pilots.

Build this capability well before expanding into a larger airspace management platform.

---

## 9. Decisions and Scope Changes (2026-11-30)

These were decided by the project owner while the MVP was being built. They take precedence over earlier sections.

### What the AI does

| Decision | Detail |
|---|---|
| One LightGBM model predicts arrival times | The model predicts ETAs (with calibrated p10–p90 windows). Corridor congestion is derived from the predicted arrival times of all planned flights, at the time each aircraft reaches each corridor. A constant-velocity model (`cv`) is the evaluation baseline and the fallback when the model can't load. |
| Route cost | `C = T + λP`. `T` comes from the model's predicted travel time, `P` is the predicted congestion penalty (0 to 1), `λ` is a fixed weight. The route engine is deterministic and never routes through no-go airspace. |
| The AI learns from observed traffic | The model also takes the **observed** speed of other aircraft on a route's corridors from live telemetry, so it can predict a developing delay before the aircraft gets there. |
| Proving the AI (M5 critical requirement) | On the real corridor network, every alternative route is about 4 to 23 minutes longer than the shortest (236–1,391 s), while normal simulated congestion costs at most about 3 minutes. So on unmodified scenarios the AI correctly agrees with shortest path. The demo scenario adds a **SYNTHETIC, labeled** corridor slowdown (e.g. an event or weather speed restriction) that **the route engine is not told about**. The AI has to infer it from the slow aircraft it observes. The evaluation reports where the AI helps and where it doesn't. **Outcome of the final run (`backend/eval-results/eval.md`): no route advantage.** The AI agreed with shortest path in all nine scenarios, the demo included (better 0, equal 9, worse 0); its measured value is ETA accuracy. *(Superseded 2026-12-02 for the live service, see "In-flight reroute and traffic horizon" below: the evaluation was measured before in-flight reroutes and has not been re-run.)* |

### Product shape

| Decision | Detail |
|---|---|
| One aircraft type | No passenger/medical split, no medical dispatch or priority (§2 out of scope). |
| Pilot access by QR pairing | A pilot scans an aircraft's QR code and their phone or tablet becomes that aircraft's pilot dashboard. No account. Codes rotate, which signs out that aircraft's screens. |
| Demo aircraft | A few simulated aircraft parked at landing sites can be paired by a judge. When the judge picks a route, the simulator flies that aircraft through the same simulated traffic (waiting for pads, spacing, slowdowns). The scripted traffic doesn't react to it, so the scenario stays repeatable. |
| Actual vs predicted vs baseline for the judge's own flight (M8) | When the judge's flight lands, the pilot screen shows the predicted vs actual arrival and how long the other route would have taken (clearly labeled "simulated"), with plain wording of which route was faster. |
| Ops login | The Monitoring view is the **AeroLink Ops** dashboard behind a login with two fixed users, `Admin` and `Judge`, with the same access. Passwords are stored only as hashes in the server's `.env`, never in the repository. There is no account system (consistent with §2). Ops also shows each demo aircraft's QR code. |
| Ops cut to a minimum (2026-12-01) | The product is **pilot-first**. Ops is one page behind the login: the Aircraft/QR page (show, print, rotate each aircraft's pairing code) and a Simulation panel (pick a scenario, Restart sends every demo aircraft home). The Ops map, traffic monitoring and evaluation panels are removed from the web app; the backend keeps their endpoints, and the B0-vs-AI results live in `backend/eval-results/eval.md`. The M6 Monitoring view is therefore not provided. |
| Advisory disclaimer on both sides | Every screen shows "Prototype · advisory only · not certified · not for flight · not ATC". Pilots and Ops acknowledge the full AI disclaimer once per session. |
| Landing page | `/` is a front door with two ways in: Pilot (scan a QR) and Ops (log in). |

### Technology and deployment

| Decision | Detail |
|---|---|
| No MQTT | Aircraft and the physical unit send telemetry over HTTP (`POST /api/telemetry` with a per-aircraft device token). Live updates go out over WebSocket. |
| SQLite | One SQLite database on a Docker volume replaces PostgreSQL. |
| Simulator in-process | The simulator runs inside the backend. Measured: this was faster than a separate process. A CLI can replay a scenario over HTTP as a hardware stand-in. |
| Own-server deployment | A two-service Docker Compose stack (backend + Caddy with TLS), on the project owner's own server, with images built in CI. This is a self-hosted demo deployment, not the cloud production infrastructure §2 rules out. |
| React web app | One React + MapLibre app with the Pilot view, the Ops dashboard and the landing page. |

### In-flight reroute and traffic horizon (2026-12-02, decided by the project owner)

These supersede the earlier "no en-route reroutes" decision (here, in [ARCHITECTURE](ARCHITECTURE.md) D3 and D8, and in the README's "Removed on purpose" line). Everything stays advisory: AeroLink suggests, the pilot decides.

| Decision | Detail |
|---|---|
| In-flight reroute offers are back, as pilot-decided advice | While a pilot's flight is flying, the backend checks every 5 s for a faster path to the same destination that leaves the current route at a node still ahead of the aircraft. AeroLink never switches a route on its own: the pilot taps **Switch** or **Keep my route** (`POST /api/flights/{id}/reroute`, `reroute-decision`: accept or decline). A declined path is never offered again on that flight. |
| The trigger | The rest of each route is scored as the AI's leg ETAs combined with the corridor speeds aircraft are flying right now (`TrafficObservation.edge_ratio`): per leg, the larger of the two times. The best alternative is offered when it saves at least 2 min **and** at least 10% of the time left on the current route. |
| Demo origin and destination | Scenario `demo_congestion` now has demo-04 at `ev-suntrax`. The reroute demo is `ev-suntrax` to `ev-water-st` (about 2 min after a restart, once the slow I-4 corridor has been observed): the pilot picks Shortest path, and in flight the popup offers the route via Bartow. `ev-orl` to `ev-water-st` does not fit one charge. |
| Result card | After an accepted reroute the landing result compares the flight with the route the pilot was flying before it switched (`alternative.role = "original"`, simulated). |
| Traffic prediction horizon | Before a flight the AI sheet offers **Now**, **15 min** or **30 min** (default 15). It sets the map's corridor colors and caps how far ahead the route engine reads its traffic forecast (`route-request.traffic_horizon_min`): a reading for a later time is read at the cap. ETAs are unchanged. While flying the picker is hidden and AeroLink chooses (the route is colored by the traffic expected when each corridor is reached). |
| Minutes only | Any duration a pilot sees is in whole minutes ("about 8 min sooner", "under 1 min"), never seconds: seconds change too often and distract the pilot. |
| Night mode follows the clock | Settings, Appearance: **Auto** (the default) switches the pilot screen to night from sunset to sunrise over Central Florida (sun below -0.833 degrees at 28.3 N, 81.6 W, from the device clock, re-checked every minute). Day and Night override it. Auto no longer follows the device's dark-mode setting. |
| Evaluation not re-run | The 0-of-N-trips results predate this feature. The live engine can recommend the detour once the slow corridor has been observed (seen on the demo, 2026-12-02); `backend/eval-results/` was not regenerated. |

### Scope freeze (2026-11-30)

From here until the MVP is finished: **no new features.** Only fixes for anything that makes the demo wrong or
broken. Hardening is cut down to what protects the demo: restart recovery, input validation with clean errors, no
secrets in logs, response-time checks and a backup note. Load/soak testing, security headers beyond the basics,
dependency audits, coverage floors, fuzzing and container resource tuning move to the post-MVP backlog.

