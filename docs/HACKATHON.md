# AeroLink: Hackathon Submission

How AeroLink meets the theme and the rules. Overview: [README](../README.md). Technical details: [ARCHITECTURE](ARCHITECTURE.md).

---

## Theme

> **Cleared for Takeoff: AI for Florida's Skies.** Build an AI-powered solution, with a working interface, that makes Advanced Air Mobility in Florida safer, more efficient, or more accessible.

### What AeroLink is

> AeroLink is a **navigation app for Florida's low-altitude air corridors**, like Google Maps for eVTOL aircraft. **Before departure** it recommends a route using **AI-predicted traffic and arrival times**, shows it next to the shortest path, and says why. It runs on corridors modeled on FDOT's Aerial Highway Network, connecting Tampa, Lakeland, Orlando, and Sebring. **AeroLink advises; it never controls. Commercial and military airspace are no-go constraints.**

### Florida fit

| Element | AeroLink |
|---|---|
| FDOT's Aerial Highway Network | corridors follow the interstates and highways, with shapes from FDOT's own highway GIS |
| FDOT AAM Business Plan (Nov 2025) | covers FDOT's first routes (Orlando–Tampa, Orlando–SunTrax, Tampa–SunTrax); corridors sit in FDOT's 1,000–3,000 ft eVTOL band |
| FDOT Phase 1A (Central Florida I-4 corridor) | eVTOL sites at Water Street (downtown Tampa), Parramore (downtown Orlando), Orlando Executive, and Sebring Regional, plus SunTrax and Lakeland Linder |
| Sebring | Sebring Regional is planning a vertiport; Highlands County is the rural end of the network |
| FDOT's federal pilot program scope | passenger eVTOL flights; aerial cargo and drone delivery are out of scope |
| Real Florida constraints | FAA airspace data (TPA and MCO Class B, MacDill AFB, Avon Park Air Force Range, and others), applied with the FDOT plan's airspace zones: Class D only with ATC coordination; Class B only on designated clearance routes; restricted and military airspace never |
| Real Florida flights | the arrival-time model is trained and validated on helicopter and light-aircraft tracks over Central Florida (adsb.lol, ODbL) as well as simulation |

### Theme pillars

| Pillar | How | Measured as |
|---|---|---|
| **Safer** | the ranking accounts for predicted congestion; routes are deterministic and stay inside a corridor graph that avoids no-go airspace; advisory only | bunching events and loss-of-separation counts in simulation (not a certified safety claim) |
| **More efficient** | better arrival-time predictions than a constant-velocity baseline, and a model that sees a developing delay from live traffic; the route engine ranks routes with them and never makes the routing worse | ETA error against the baseline (in flight 62.4 s against 119.8 s, `aerolink-gbm.json`); door-to-door trip time B0 against AI: equal in all nine scenarios, the demo included (2,489.5 s mean and 2,782 s p95 for both, `eval.md`), so **no route advantage was found** on this network |
| **More accessible** | no account or app install: a pilot scans an aircraft's QR code and any phone or tablet becomes that aircraft's pilot dashboard; the network reaches rural Sebring | not measured |

All claims are simulation results measured against shortest-path routing. AeroLink is not certified and not for real flight.

---

## Requirement 1: AI is a real part of the solution

### What the AI does

One machine-learning model, in one place:

| AI component | Rules category | Function |
|---|---|---|
| `aerolink-gbm`: LightGBM quantile model, calibrated with MAPIE, trained on simulated and real Central Florida tracks | prediction | predicts how long an aircraft needs to reach the end of each candidate route, with a calibrated p10 to p90 window; it also takes the **observed** speed of other aircraft on the route's corridors, so it can predict a delay that is developing before the aircraft gets there |

The predicted arrival times of all planned flights become a predicted congestion level per corridor and minute. A deterministic route engine then ranks the candidate routes by `C = T + λP` (travel time plus a weight times the predicted congestion penalty). AI predicts; deterministic code builds and ranks the routes, and never routes outside the corridor graph.

### Why it is essential

Without prediction a navigation app can only rank routes by distance and current conditions, and the shortest path is always chosen even when traffic is about to slow it down. The model supplies what a fixed rule cannot: it sees from the aircraft it observes that a corridor is slowing, and predicts when the aircraft will reach each leg. Take the model out and the ETA windows, the predicted congestion and the inference of a developing delay disappear: the constant-velocity fallback (the service shows a "degraded" badge when it is in use) cannot see a slowdown that has not reached the aircraft yet.

### How we prove it

`backend/eval-results/eval.md` compares **shortest path (B0)** with **AeroLink AI** on every simulated scenario, with the PLAN M8 metrics and a repeatability check. The demo scenario `demo_congestion` contains a **synthetic, labeled slowdown on one corridor that the route engine is not told about**; the AI sees it only through the speed of the aircraft it observes. Result: the AI agrees with shortest path on every scenario, the demo included, and the results say so.

On the demo scenario B0 and AI both have a door-to-door mean of 2,489.5 s and a p95 of 2,782 s (AI minus B0 +0.0 s, `eval.md`). Departure window and margin: none, because `demo-route.json` has `window_s` null (no window: the AI never recommends the detour; 0 of 120 sampled departures). The recommendation differs from shortest path on 0 of 10 demo trips and in 0 trips in every other scenario (`eval.md`). After the retrain (`aerolink-gbm.json`), in-flight ETA mean error is 62.4 s against 119.8 s for `cv` and departure ETA mean error is 139.4 s against 190.3 s for `cv`; p10 to p90 coverage is 0.73 in flight and 0.74 at departure, both below the 0.80 target.

---

## Requirement 2: An interface someone can use

| Interface | User | What they do |
|---|---|---|
| **Landing page** `/` | everyone | choose **Pilot** (scan a QR) or **Ops** (log in) |
| **AeroLink Ops** `/ops` (login as `Judge`) | judges, operations staff | the Aircraft page (every demo aircraft's QR code: show full screen, print, rotate) and a Simulation panel (scenario, **Restart**) |
| **Pilot** `/pilot` (paired by QR, from a phone) | a pilot | "Where to?", route options with the shortest path and the **Recommended** route side by side, the cost comparison and the explanation, a traffic prediction horizon (Now / 15 min / 30 min), **Use this route**, the live flight with a "Faster route available" popup (**Switch** / **Keep my route**) when a quicker path opens up, and the result card after landing |

---

## Demo script (about 6 minutes, honest outcome)

Preparation (not timed): `scripts/demo.sh` starts the stack, restarts the scenario so every demo aircraft is at its home pad, and prints the URLs, the demo route, the simulator speed (about 18, chosen so the flight lasts about 2.5 minutes; `--speed` changes it) and the expected landing time. Wait about 10 seconds, then log in to Ops as `Judge` on the projector (the Aircraft page `/ops` opens). Have a phone ready. The B0 against AI numbers are read from `backend/eval-results/eval.md`, not from an Ops panel.

**The honest story:** on this network a detour never paid off, so the AI agrees with shortest path (B0 equals AI in all nine scenarios). The demo scenario has a **synthetic, labeled** slowdown on the corridor of the shortest route that the route engine is not told about. What the demo shows is what the AI does deliver: a predicted arrival time and congestion that you can compare with what really happens, a slowdown that becomes visible from live traffic, and routing that is never worse.

1. **Two ways in (0:30).** The landing page: Pilot and Ops. Log in to Ops as `Judge`; the AI disclaimer and the persistent line "Prototype · advisory only · not certified · not for flight · not ATC". Ops is only the QR page and the Simulation panel; the demo is the pilot's.
2. **A pilot gets into an aircraft (1:00).** On `/ops`, show `demo-01`'s QR full screen. (Before a take, the Simulation panel's **Restart** sends every demo aircraft back to its home pad.) Scan it with the phone: the phone opens, acknowledges the one-time disclaimer, and becomes the pilot dashboard for that aircraft, with its callsign and no account.
3. **Where to? (1:00).** The pilot picks the demo destination (`ev-lal` to `ev-water-st`, `demo-route.json`). The options appear with ETA windows and predicted congestion; "Why this route" shows `T`, `P`, `λ` and `C` and the plain-text explanation, and the screen says "AI agrees with shortest path". Say why: the alternatives are longer (`eval.md`), so the AI stays on the shortest route.
4. **Fly it (about 2:30, the landing time `demo.sh` printed).** **Use this route.** The aircraft takes off in the simulator and flies; show it moving on the phone's map. The pilot's live ETA moves later than the prediction as the hidden slowdown takes effect.
5. **The result (1:00).** The aircraft lands and the pilot's result card shows predicted against actual arrival, and how long the **next-best route** would have taken in the simulation (labeled simulated; the card states a fact and does not credit the AI). Read out from `backend/eval-results/eval.md` (the honest NO-WIN result, no AI route advantage on the demo): B0 and AI are equal, 2,489.5 s mean door-to-door for both (`eval.md`); the AI's value is ETA accuracy (62.4 s against 119.8 s mean error, `aerolink-gbm.json`).
6. **Sign-out (0:30).** On `/ops` choose **Rotate code**: the phone is sent back to the landing page.

Total: about 6.5 minutes with the flight at the default speed.

**Optional segment: the in-flight reroute (about 2 minutes, after step 5, or instead of steps 3 to 5).** It uses `demo-04` at `ev-suntrax`. Prepare it: wait about 2 minutes (wall time) after a restart, so the slow I-4 corridor has been observed. `scripts/demo.sh` prints these lines too.

1. **Pair demo-04 (0:20).** On `/ops` show `demo-04`'s QR and scan it (the phone becomes its pilot dashboard).
2. **Choose the shortest path (0:20).** Pick `ev-water-st` as the destination (not `ev-orl`: that trip does not fit one charge). Choose **Shortest path**. The AI then recommends the Bartow detour itself; choosing Shortest is the pilot overriding it. (If the AI recommends the shortest route in your run, just take the Recommended option.) Optionally show the horizon picker on the AI sheet. Tap **Go**.
3. **The offer (about 5 s after takeoff).** The popup "Faster route available" appears with the route via Bartow, about 8 min faster, drawn dashed on the map, with "Advisory only. You decide." Say that AeroLink noticed from the speeds aircraft are flying right now on the I-4 corridor that the pilot's current route is slowing.
4. **Switch (0:20).** Tap **Switch** before the aircraft reaches Lakeland (about 30 s of wall time at the default speed). The simulated flight leaves its path at the offered node.
5. **The result (0:30).** After landing the result card says how much switching saved (simulated) against the route the pilot was on before. Measured on 2026-12-02 (real simulator, `SIM_SPEED` 18, seed 61): the offer came 3.5 s after selection and saved 643 s, with 31.5 s of wall time from the offer to `wp-lakeland`; the chosen route took 2,148 s against 2,913 s for the original route (765 s saved, simulated).

The full run is automated as `scripts/demo.sh --check`.

---

## Judge access

| Item | Value |
|---|---|
| Site | https://aerolink.jr-cho.com |
| Ops user | `Judge` |
| Password | **given by the team** (never written in this repository) |
| Scan a demo QR | log in (the Aircraft page `/ops` opens), and scan a demo aircraft's QR with a phone camera; the phone becomes that aircraft's pilot dashboard |
| Repository | *TBD* |
| Eval results | `backend/eval-results/` |
| Run locally | [README Quickstart](../README.md#quickstart) |

---

## Anticipated questions

**Is this air traffic control?**
No. AeroLink is a navigation aid: it predicts traffic and recommends a route; the pilot decides. It never approves, rejects, or holds a flight, and nothing it shows is a clearance. Real ATC stays by voice radio.

**Is this about airliners?**
No. AeroLink routes only low-altitude AAM flights. Commercial and military airspace are constraints it routes around.

**Why not just shortest path?**
Shortest path ignores traffic that is about to build. That is the B0 baseline in the evaluation. On the demo scenario B0 and AI are equal: 2,489.5 s mean door-to-door for both (`eval.md`). The AI does not help on any scenario here: it agrees with shortest path on all nine, the demo included (`eval.md`: better 0, equal 9, worse 0). On the other eight the alternatives are 236 s to 1,391 s longer than the shortest route (`eval.md`), so agreeing is correct there. Its measured value is better ETA predictions: in-flight mean ETA error 62.4 s against 119.8 s for `cv` (`aerolink-gbm.json`).

**Why didn't the AI just recommend the detour?**
It does, once the slow corridor has been observed: the route engine now reads the speeds aircraft are flying right now. The demo shows the pilot overriding that advice (choosing Shortest path) and AeroLink offering the detour again in flight, which the pilot is free to accept or decline. The evaluation's "0 of N trips" figures were measured before this and have not been re-run.

**Does AeroLink reroute the aircraft?**
No. It offers a faster route when one saves at least 2 minutes and 10% of the time left, and the pilot taps Switch or Keep my route. Nothing changes without the pilot's answer, and nothing it shows is a clearance.

**Is the demo rigged?**
The demo scenario adds a **synthetic slowdown, labeled as such**, on one corridor, which the route engine is not told about. We say so on screen and in the results, and we do not claim a route win: the AI agrees with shortest path everywhere, the demo included.

**What if the model fails?**
The service falls back to a constant-velocity forecaster (`cv`), responses carry `degraded: true`, and both views show a badge "Prediction model unavailable: ranking uses a simple baseline". Routes are still valid corridor paths.

**Can AI produce an unsafe route?**
No route leaves the corridor graph, which is built so that no corridor touches no-go airspace. The AI only changes predicted times and the ranking of valid options. AeroLink does not establish flight safety or regulatory validity.

**Do corridors fly through controlled airspace?**
Only the way FDOT's plan allows. Corridors avoid controlled airspace when possible. Class D airports are crossed only when there is no clear altitude, and those legs need coordination with the tower. Class B, which FDOT says needs "special procedures", is crossed only on designated clearance routes into downtown Tampa and Orlando, like today's helicopter routes. Class C and restricted or military airspace are never entered.

**Why simulated traffic?**
Commercial eVTOL operations have not started in Florida. Simulation provides ground truth and repeatable scenarios. Real helicopter and light-aircraft tracks over Central Florida are used offline to train and validate the model.

**Where did the landing sites come from?**
eVTOL sites come from FDOT's Phase 1A plan; Water Street and Parramore are modeled sites until FDOT names its own.

**Is there hardware?**
A physical unit (an ESP32 with a GNSS receiver) can be registered as a pairable aircraft and send its position to the same endpoint the simulator uses (`POST /api/telemetry`, see [contracts/README.md](../contracts/README.md#the-physical-units-telemetry-request)). Its firmware is not in this repository; the software runs without it.

**Did you build everything from scratch?**
No. We reused LightGBM and MAPIE, NetworkX, FastAPI, SQLite, Caddy, MapLibre and Protomaps, FAA airspace open data, FDOT highway GIS and adsb.lol flight data. Custom code covers what does not exist openly: the route engine, the corridor network, and the simulator.

**Is this a safety system?**
No. Its safety-related metrics are simulation results, and AeroLink is a prototype that is not certified and not for flight.

---

## Sources

- [Florida Trend: FDOT Aerial Highway Network and Phase 1A](https://www.floridatrend.com/feature/2026/11/11/vertical-integration)
- [Florida HB 1093 summary](https://www.hklaw.com/en/insights/publications/2026/04/new-legislation-clears-the-runway-for-vertiport-development-in-florida)
- [Sebring Airport vertiport planning](https://sebring-airport.com/?p=4963)
- [FAA UAM ConOps 2.0 summary](https://www.halldale.com/civil-aviation/21140-cat-faa-considering-air-taxi-corridors-passing-lanes)
- [ASTM F3548-21](https://store.astm.org/f3548-21.html)
- [FDOT AAM Business Plan summary](https://www.urbanairmobilitynews.com/new-city-projects/florida-dot-publishes-its-aam-network-development-plan/)
- [FAA EB 105A Vertiport Design](https://www.faa.gov/airports/engineering/engineering_briefs/eb_105a_vertiports)

---

## Submission checklist

Confirm against the official rules. Only ticked when true, with the evidence.

- [x] README current and data attribution present ([README](../README.md#data-and-attribution))
- [ ] Repository public
- [ ] Site deployed at `https://aerolink.jr-cho.com` and judge access sent (upgrade runbook: [DEPLOY.md](DEPLOY.md); the team runs it)
- [ ] Evaluation results filled from committed runs (results are filled in from `backend/eval-results/eval.md`; the result files are not committed yet, so this box stays unticked)
- [ ] `scripts/demo.sh --check` passes (nine steps, screenshots saved)
- [ ] Real-phone check done ([DEPLOY.md](DEPLOY.md#real-phone-check))
- [ ] Demo rehearsed end to end at the venue (network, projector, phone)
- [ ] Backup demo video recorded
