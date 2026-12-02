# AeroLink contracts v5.0

JSON Schemas (`schemas/`) are the source of truth; the Pydantic models in `backend/src/aerolink/contracts.py` mirror
them and `backend/tests/test_models.py` proves the two agree. Every message carries `"schema_version": "5.0"`.
`examples/<message>/valid` and `examples/<message>/invalid` hold the cases the tests check.

AeroLink is **advisory only**: a prototype, not certified, not for flight, not ATC. Route responses carry no disclaimer
text; the screens get it from `GET /api/disclaimer`.

| Message | Where it travels | Schema |
|---|---|---|
| `telemetry` | `POST /api/telemetry` (one record or a batch of 1 to 100), and the in-process simulator | `telemetry` |
| `route-request` | `POST /api/routes` | `route-request` |
| `route-response` | the answer to a route request | `route-response` |
| `route-selection` | `POST /api/flights` (the option the pilot picked) | `route-selection` |
| `reroute-decision` | `POST /api/flights/{id}/reroute` (the pilot accepts or declines an in-flight reroute offer) | `reroute-decision` |
| `flight` | `GET /api/flights/{id}`; `pilot-snapshot.flight`; `live-snapshot.flight_results[]` | `flight` |
| `traffic` | `GET /api/traffic`; `live-snapshot.traffic` | `traffic` |
| `live-snapshot` | `WS /ws/live` (Ops) | `live-snapshot` |
| `pilot-snapshot` | `WS /ws/pilot` (one paired aircraft; carries the in-flight `reroute_offer`) | `pilot-snapshot` |

Shared definitions (`common.schema.json`): ids, timestamps (RFC 3339, UTC), `lat`/`lon` in degrees, `alt_m` in meters
above mean sea level, `heading_deg` in degrees clockwise from true north (0 to under 360), the `forecaster`
(`aerolink-gbm` | `cv`), the route `method` (`shortest` | `aerolink`) and the pieces below.

## Meanings worth knowing

* **Cost.** `cost.total = cost.travel_time_s + cost.lambda * cost.congestion_penalty` (C = T + lambda * P).
  `travel_time_s` is T: cruise time plus the pad and junction waits the engine predicts. `congestion_penalty` is P,
  the engine's bunching risk (0 to 1). `lambda` is the engine's `mu_risk_s`: seconds of cost per unit of P (0 for the
  `shortest` method, which predicts no waits and no risk).
* **Options.** `options[]` is ranked best first and `is_recommended` is true on the first one only. The shortest-path
  baseline is always present and `is_shortest` is true on exactly one option, wherever it ranks. `eta.time` is the
  predicted arrival including waits, `eta.p10`/`eta.p90` its window.
* **Segments.** One per leg of `path`, in order. `enter_at` is the predicted time the aircraft reaches the leg's
  `from` node (the first is the request time). `level` and `expected_aircraft` are the traffic forecast for the
  leg at the times the aircraft reaches its two ends: the busier level, and the larger expected number of aircraft
  arriving in that minute.
* **Degraded.** `degraded` is true when the `cv` fallback produced the answer because `aerolink-gbm` could not load.
  `forecaster` names the one that did.
* **Flight result.** After landing, `result.difference_s = alternative.travel_time_s - chosen.travel_time_s`: positive
  means the chosen route was faster. The alternative is always a simulation (`simulated: true`). `chosen` and
  `alternative` say what they were with `is_recommended` / `is_shortest` (there is no `method`: an option is not
  "aerolink" just because the AI ranks the options). `alternative.role` is why it was simulated: `shortest` (the
  chosen option was the recommended one and not the shortest), `recommended` (the chosen one was the shortest and not
  the recommended), or `next_best` (the chosen one was both: the best other flyable option), or `original` (the pilot accepted an
  in-flight reroute: the alternative is the route the flight was on before it switched, simulated to the end; see
  `flight/valid/landed-after-reroute.json`). When there is no other
  flyable option, `alternative` and `difference_s` are null and `alternative_reason` says why (otherwise it is null).
* **Traffic horizon.** `route-request.traffic_horizon_min` is optional and is `0`, `15`, `30` or null (absent or null:
  no limit). It caps how far ahead the route engine reads its traffic forecast: traffic for a point the aircraft
  reaches later than now plus this many minutes is read at that limit instead. ETAs are not changed. See
  `route-request/valid/pilot-with-horizon.json`.
* **In-flight reroute offer.** `pilot-snapshot.reroute_offer` is null, or a faster way to the same destination
  for the flight in progress: `offer_id`, `flight_id`, `switch_node` (the node still ahead of the aircraft where the
  new route leaves the current one), `path` and `waypoints` (the whole new route, origin to destination),
  `current_remaining_s` and `offered_remaining_s` (the time left on each, scored from the AI's leg times and the corridor
  speeds aircraft are flying now), `saving_s`, a `reason` and an `explanation`. It is only an offer: the pilot answers
  with a `reroute-decision`, and the offer disappears when the aircraft passes `switch_node`. An example with an
  offer is `pilot-snapshot/valid/flying-with-reroute-offer.json`.
* **Telemetry.** Only `schema_version`, `aircraft_id`, `timestamp`, `lat`, `lon`, `heading_deg` and
  `ground_speed_mps` are required. `alt_m` is optional. Three further optional fields exist because the live-track
  code needs them: `vertical_speed_mps` (with the ground speed it tells a parked aircraft from a hovering one),
  `fix` and `hdop` (a unit's GNSS quality: a record with `fix` other than `3d`, or `hdop` above 5, is dropped).
  There is no message id: a record is identified by its aircraft and timestamp.
* **`live-snapshot.flights[]`** lists every active (planned or flying) flight. `origin` and `destination` are the
  first and last node of `path`. `predicted_eta` is the AI's arrival time and `predicted_p10` / `predicted_p90` its
  likely range (the chosen option's `eta`). `live_eta` is the current estimate from the aircraft's live position, the
  same value as `flight.live_eta` in the pilot snapshot; null when it is not computable (planned, or no position).
* **`sim.state`** in `live-snapshot` is a non-empty string; the service defines its values.

## The physical unit's telemetry request

A registered physical unit (kind `unit`) reports its position with one authenticated HTTP request, about once a second.
`python -m aerolink.service.devices provision <id> --callsign <CALLSIGN>` (or `rotate-token <id>`) prints the **device
token** once; only its hash is stored. The firmware keeps the token secret and sends it as a bearer token.

```http
POST https://<site>/api/telemetry
Authorization: Bearer <device token>
Content-Type: application/json

{"schema_version":"5.0","aircraft_id":"<unit id>","timestamp":"2026-11-24T12:30:10Z","lat":28.0395,"lon":-81.9498,"alt_m":300.0,"heading_deg":85.5,"ground_speed_mps":58.2}
```

`<site>` is the public address in the unit's QR label (`AEROLINK_SITE`). The body is one telemetry record (above) or a
JSON array of 1 to 100 records. Required: `schema_version`, `aircraft_id` (the unit's own id), `timestamp` (RFC 3339 with
a zone), `lat`, `lon`, `heading_deg` (0 to under 360) and `ground_speed_mps` (0 to 150). Optional: `alt_m`,
`vertical_speed_mps`, `fix` (`none`, `2d` or `3d`) and `hdop`. Unknown fields are errors.

| Answer | Meaning |
|---|---|
| `202` `{"accepted": N, "dropped": {...}}` | accepted. `dropped` counts records the live-track rules skipped: `duplicate`, `out_of_order` (a timestamp not newer than the last accepted one) and `poor_fix` (`fix` other than `3d`, or `hdop` above 5). These are not errors. |
| `401` `token_required` / `invalid_token` | no `Authorization` header, or an unknown token |
| `403` `wrong_aircraft` | a record names another aircraft than the token's |
| `422` `invalid_telemetry` | a validation error, or a position outside the network area (with a 10 km margin), or a timestamp more than 5 minutes old or 30 seconds ahead. A batch with one bad record is rejected whole: nothing from it is kept. |

After an outage, send the backlog in batches of up to 100, oldest first. Errors have the shape
`{"detail": {"error": "<code>", "message": "<text>"}}`; a `422` for a contract message adds `errors: [{loc, message}]`.

## What changed from v4

Removed messages: `health` (unit status comes from the aircraft registry), `flight-status` (server state is exposed
through `/api/state` and the snapshots). Removed fields: the aircraft-type field everywhere (there is one aircraft type);
telemetry `message_id`, `position`/`motion`/`fix` objects (now flat), `active_flight_id`, `callsign`; route response `revision`, `expires_at` (both only reroutes used), `summary` (now `explanation` on each
option), the per-route `rank`, `label`, `est_time_s`, `expected_wait_s`, `bunching_risk`, `traffic`, `cost_terms`,
`reason`, `eta[]` (replaced by `cost`, `eta` and `segments`) and the method value `classical` (now `shortest`); route
selection `route_id` (now `option_id`); traffic `aircraft_id`, `message_id`, the `aircraft[]` list and `off_route`.

## Examples

### Telemetry (one record)

```json
{
  "schema_version": "5.0",
  "aircraft_id": "unit-001",
  "timestamp": "2026-11-24T12:30:10Z",
  "lat": 28.0395,
  "lon": -81.9498,
  "alt_m": 300.0,
  "heading_deg": 85.5,
  "ground_speed_mps": 58.2
}
```

### Telemetry (batch)

```json
[
  {
    "schema_version": "5.0",
    "aircraft_id": "unit-001",
    "timestamp": "2026-11-24T12:30:10Z",
    "lat": 28.0395,
    "lon": -81.9498,
    "alt_m": 300.0,
    "heading_deg": 85.5,
    "ground_speed_mps": 58.2
  },
  {
    "schema_version": "5.0",
    "aircraft_id": "unit-001",
    "timestamp": "2026-11-24T12:30:11Z",
    "lat": 28.0396,
    "lon": -81.949,
    "alt_m": 300.0,
    "heading_deg": 85.5,
    "ground_speed_mps": 58.2
  },
  {
    "schema_version": "5.0",
    "aircraft_id": "unit-001",
    "timestamp": "2026-11-24T12:30:12Z",
    "lat": 28.0397,
    "lon": -81.9482,
    "alt_m": 300.0,
    "heading_deg": 85.5,
    "ground_speed_mps": 58.2
  }
]
```

### Route request

```json
{
  "schema_version": "5.0",
  "message_id": "6f1c2a4e-8b3d-4c1a-9e2f-0a1b2c3d4e5f",
  "request_id": "1b9d6bcd-bbfd-4b2d-9b5d-ab8dfbbd4bed",
  "aircraft_id": "demo-01",
  "timestamp": "2026-11-24T12:30:10Z",
  "destination_node": "ev-orl"
}
```

### Route response

```json
{
  "schema_version": "5.0",
  "message_id": "6f1c2a4e-8b3d-4c1a-9e2f-0a1b2c3d4e5f",
  "request_id": "1b9d6bcd-bbfd-4b2d-9b5d-ab8dfbbd4bed",
  "aircraft_id": "demo-01",
  "status": "ok",
  "method": "aerolink",
  "forecast_time": "2026-11-24T12:30:10Z",
  "forecaster": "aerolink-gbm",
  "degraded": false,
  "graph_version": "central-fl-v1",
  "constraints_cycle": "2026-10-29",
  "reason": null,
  "options": [
    {
      "option_id": "9a8b7c6d-5e4f-4a3b-8c2d-1e0f9a8b7c6d",
      "is_recommended": true,
      "is_shortest": false,
      "distance_m": 81000.0,
      "path": ["ev-lal", "wp-haines-city", "wp-lake-wales", "ev-orl"],
      "waypoints": [[28.0395, -81.9498, 300.0], [28.1021, -81.721, 310.0], [28.5455, -81.3342, 60.0]],
      "eta": {"time": "2026-11-24T12:49:10Z", "p10": "2026-11-24T12:47:40Z", "p90": "2026-11-24T12:51:50Z"},
      "cost": {"travel_time_s": 1180.0, "congestion_penalty": 0.04, "lambda": 600.0, "total": 1204.0},
      "segments": [
        {
          "from": "ev-lal",
          "to": "wp-haines-city",
          "enter_at": "2026-11-24T12:30:10Z",
          "level": "low",
          "expected_aircraft": 0.1
        },
        {
          "from": "wp-haines-city",
          "to": "wp-lake-wales",
          "enter_at": "2026-11-24T12:38:00Z",
          "level": "low",
          "expected_aircraft": 0.3
        },
        {
          "from": "wp-lake-wales",
          "to": "ev-orl",
          "enter_at": "2026-11-24T12:44:30Z",
          "level": "low",
          "expected_aircraft": 0.2
        }
      ],
      "explanation": "Recommended: about 20 min to Orlando Executive, light traffic. It takes 1 min longer than the shortest path but avoids predicted heavy traffic at Auburndale."
    },
    {
      "option_id": "3e2b8f8c-5d6a-4b7e-8c9d-0e1f2a3b4c5d",
      "is_recommended": false,
      "is_shortest": true,
      "distance_m": 74000.0,
      "path": ["ev-lal", "wp-auburndale", "wp-lakeland", "wp-bartow", "ev-orl"],
      "waypoints": [[28.0395, -81.9498, 300.0], [28.1021, -81.721, 310.0], [28.5455, -81.3342, 60.0]],
      "eta": {"time": "2026-11-24T12:49:40Z", "p10": "2026-11-24T12:48:10Z", "p90": "2026-11-24T12:52:30Z"},
      "cost": {"travel_time_s": 1170.0, "congestion_penalty": 0.31, "lambda": 600.0, "total": 1356.0},
      "segments": [
        {
          "from": "ev-lal",
          "to": "wp-auburndale",
          "enter_at": "2026-11-24T12:30:10Z",
          "level": "low",
          "expected_aircraft": 0.2
        },
        {
          "from": "wp-auburndale",
          "to": "wp-lakeland",
          "enter_at": "2026-11-24T12:36:40Z",
          "level": "heavy",
          "expected_aircraft": 2.4
        },
        {
          "from": "wp-lakeland",
          "to": "ev-orl",
          "enter_at": "2026-11-24T12:41:20Z",
          "level": "moderate",
          "expected_aircraft": 1.1
        }
      ],
      "explanation": "Shortest path: about 20 min to Orlando Executive. Heavy traffic is predicted at Auburndale around 12:37, which adds delay."
    }
  ]
}
```

### Route selection

```json
{
  "schema_version": "5.0",
  "message_id": "6f1c2a4e-8b3d-4c1a-9e2f-0a1b2c3d4e5f",
  "request_id": "1b9d6bcd-bbfd-4b2d-9b5d-ab8dfbbd4bed",
  "aircraft_id": "demo-01",
  "option_id": "9a8b7c6d-5e4f-4a3b-8c2d-1e0f9a8b7c6d",
  "timestamp": "2026-11-24T12:30:40Z"
}
```

### Reroute decision

```json
{
  "schema_version": "5.0",
  "message_id": "0b0c7a52-6a4e-4a8f-8d0e-5c1e2f3a4b5c",
  "offer_id": "7d3f6c1e-2b4a-4c8e-9f10-3a5b6c7d8e90",
  "decision": "accept"
}
```

`POST /api/flights/{flight_id}/reroute`, sent by the pilot of that aircraft. `offer_id` is the `reroute_offer.offer_id`
being answered. `decision` is `accept` (the flight switches to the offered route) or `decline` (that route is not
offered again on this flight). Answers: the updated `flight`; `409` `not_flying` or `offer_expired` (the offer is gone, or
the aircraft already passed the switch node); `422` `route_not_flyable`.

### Flight

```json
{
  "schema_version": "5.0",
  "flight_id": "c0ffee00-1234-4abc-8def-0123456789ab",
  "aircraft_id": "demo-01",
  "status": "landed",
  "option": {
    "option_id": "9a8b7c6d-5e4f-4a3b-8c2d-1e0f9a8b7c6d",
    "is_recommended": true,
    "is_shortest": false,
    "distance_m": 81000.0,
    "path": ["ev-lal", "wp-haines-city", "wp-lake-wales", "ev-orl"],
    "waypoints": [[28.0395, -81.9498, 300.0], [28.1021, -81.721, 310.0], [28.5455, -81.3342, 60.0]],
    "eta": {"time": "2026-11-24T12:49:10Z", "p10": "2026-11-24T12:47:40Z", "p90": "2026-11-24T12:51:50Z"},
    "cost": {"travel_time_s": 1180.0, "congestion_penalty": 0.04, "lambda": 600.0, "total": 1204.0},
    "segments": [
      {
        "from": "ev-lal",
        "to": "wp-haines-city",
        "enter_at": "2026-11-24T12:30:10Z",
        "level": "low",
        "expected_aircraft": 0.1
      },
      {
        "from": "wp-haines-city",
        "to": "wp-lake-wales",
        "enter_at": "2026-11-24T12:38:00Z",
        "level": "low",
        "expected_aircraft": 0.3
      },
      {
        "from": "wp-lake-wales",
        "to": "ev-orl",
        "enter_at": "2026-11-24T12:44:30Z",
        "level": "low",
        "expected_aircraft": 0.2
      }
    ],
    "explanation": "Recommended: about 20 min to Orlando Executive, light traffic. It takes 1 min longer than the shortest path but avoids predicted heavy traffic at Auburndale."
  },
  "predicted_eta": "2026-11-24T12:49:10Z",
  "live_eta": "2026-11-24T12:49:40Z",
  "result": {
    "chosen": {
      "is_recommended": true,
      "is_shortest": false,
      "predicted_arrival": "2026-11-24T12:49:10Z",
      "actual_arrival": "2026-11-24T12:49:40Z",
      "travel_time_s": 1170.0
    },
    "alternative": {
      "role": "shortest",
      "is_recommended": false,
      "is_shortest": true,
      "travel_time_s": 1290.0,
      "simulated": true
    },
    "alternative_reason": null,
    "difference_s": 120.0
  }
}
```

### Traffic

```json
{
  "schema_version": "5.0",
  "forecast_time": "2026-11-24T12:30:10Z",
  "edges": [
    {"edge": "wp-lakeland->wp-bartow", "now": "moderate", "in_15_min": "heavy", "in_30_min": "moderate"},
    {"edge": "wp-auburndale->wp-lakeland", "now": "low", "in_15_min": "moderate", "in_30_min": "low"}
  ]
}
```

### Live snapshot

```json
{
  "schema_version": "5.0",
  "server_time": "2026-11-24T12:30:10Z",
  "forecaster": "aerolink-gbm",
  "degraded": false,
  "sim": {"scenario": "demo_congestion", "state": "running", "sim_time_s": 10.0},
  "aircraft": [
    {
      "id": "demo-01",
      "callsign": "DEMO1",
      "kind": "demo",
      "lat": 28.1021,
      "lon": -81.721,
      "alt_m": 310.0,
      "heading_deg": 85.5,
      "ground_speed_mps": 58.2,
      "status": "flying",
      "last_seen": "2026-11-24T12:30:10Z"
    },
    {
      "id": "demo-02",
      "callsign": "DEMO2",
      "kind": "demo",
      "lat": 28.5455,
      "lon": -81.3342,
      "alt_m": 25.0,
      "heading_deg": 0.0,
      "ground_speed_mps": 0.0,
      "status": "idle",
      "last_seen": "2026-11-24T12:30:10Z"
    },
    {
      "id": "sim-p03",
      "callsign": "SIMP03",
      "kind": "sim",
      "lat": 28.06,
      "lon": -81.8,
      "alt_m": 305.0,
      "heading_deg": 120.0,
      "ground_speed_mps": 61.0,
      "status": "flying",
      "last_seen": "2026-11-24T12:30:10Z"
    }
  ],
  "flights": [
    {
      "id": "c0ffee00-1234-4abc-8def-0123456789ab",
      "aircraft_id": "demo-01",
      "path": ["ev-lal", "wp-haines-city", "wp-lake-wales", "ev-orl"],
      "origin": "ev-lal",
      "destination": "ev-orl",
      "predicted_eta": "2026-11-24T12:49:10Z",
      "predicted_p10": "2026-11-24T12:48:10Z",
      "predicted_p90": "2026-11-24T12:50:40Z",
      "live_eta": "2026-11-24T12:49:40Z"
    }
  ],
  "traffic": {
    "schema_version": "5.0",
    "forecast_time": "2026-11-24T12:30:10Z",
    "edges": [
      {"edge": "wp-lakeland->wp-bartow", "now": "moderate", "in_15_min": "heavy", "in_30_min": "moderate"},
      {"edge": "wp-auburndale->wp-lakeland", "now": "low", "in_15_min": "moderate", "in_30_min": "low"}
    ]
  },
  "flight_results": []
}
```

### Pilot snapshot

```json
{
  "schema_version": "5.0",
  "server_time": "2026-11-24T12:30:10Z",
  "aircraft": {
    "id": "demo-01",
    "callsign": "DEMO1",
    "kind": "demo",
    "lat": 28.1021,
    "lon": -81.721,
    "alt_m": 310.0,
    "heading_deg": 85.5,
    "ground_speed_mps": 58.2,
    "status": "flying",
    "last_seen": "2026-11-24T12:30:10Z"
  },
  "flight": {
    "schema_version": "5.0",
    "flight_id": "c0ffee00-1234-4abc-8def-0123456789ab",
    "aircraft_id": "demo-01",
    "status": "flying",
    "option": {
      "option_id": "9a8b7c6d-5e4f-4a3b-8c2d-1e0f9a8b7c6d",
      "is_recommended": true,
      "is_shortest": false,
      "distance_m": 81000.0,
      "path": ["ev-lal", "wp-haines-city", "wp-lake-wales", "ev-orl"],
      "waypoints": [[28.0395, -81.9498, 300.0], [28.1021, -81.721, 310.0], [28.5455, -81.3342, 60.0]],
      "eta": {"time": "2026-11-24T12:49:10Z", "p10": "2026-11-24T12:47:40Z", "p90": "2026-11-24T12:51:50Z"},
      "cost": {"travel_time_s": 1180.0, "congestion_penalty": 0.04, "lambda": 600.0, "total": 1204.0},
      "segments": [
        {
          "from": "ev-lal",
          "to": "wp-haines-city",
          "enter_at": "2026-11-24T12:30:10Z",
          "level": "low",
          "expected_aircraft": 0.1
        },
        {
          "from": "wp-haines-city",
          "to": "wp-lake-wales",
          "enter_at": "2026-11-24T12:38:00Z",
          "level": "low",
          "expected_aircraft": 0.3
        },
        {
          "from": "wp-lake-wales",
          "to": "ev-orl",
          "enter_at": "2026-11-24T12:44:30Z",
          "level": "low",
          "expected_aircraft": 0.2
        }
      ],
      "explanation": "Recommended: about 20 min to Orlando Executive, light traffic. It takes 1 min longer than the shortest path but avoids predicted heavy traffic at Auburndale."
    },
    "predicted_eta": "2026-11-24T12:49:10Z",
    "live_eta": "2026-11-24T12:49:50Z",
    "result": null
  },
  "nearby": [
    {
      "id": "sim-p03",
      "callsign": "SIMP03",
      "kind": "sim",
      "lat": 28.06,
      "lon": -81.8,
      "alt_m": 305.0,
      "heading_deg": 120.0,
      "ground_speed_mps": 61.0,
      "status": "flying",
      "last_seen": "2026-11-24T12:30:10Z"
    }
  ],
  "route_congestion": [
    {
      "from": "ev-lal",
      "to": "wp-haines-city",
      "enter_at": "2026-11-24T12:30:10Z",
      "level": "low",
      "expected_aircraft": 0.1
    },
    {
      "from": "wp-haines-city",
      "to": "wp-lake-wales",
      "enter_at": "2026-11-24T12:38:00Z",
      "level": "low",
      "expected_aircraft": 0.3
    },
    {
      "from": "wp-lake-wales",
      "to": "ev-orl",
      "enter_at": "2026-11-24T12:44:30Z",
      "level": "low",
      "expected_aircraft": 0.2
    }
  ],
  "reroute_offer": null
}
```
