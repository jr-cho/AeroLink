"""Message models for AeroLink contracts v5.0.

The JSON Schemas in contracts/schemas/ are the source of truth. These Pydantic
models mirror them for use in Python; tests/test_models.py proves the two agree
on every example and on generated mutations. ``contracts/README.md`` lists every message.

Parse incoming JSON with `Model.model_validate_json(raw)`.
"""

from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, RootModel, model_validator

SCHEMA_VERSION = "5.0"

# --- shared types (common.schema.json) ----------------------------------------
SchemaVersion = Literal["5.0"]
AircraftId = Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9-]{1,31}$")]
Callsign = Annotated[str, Field(pattern=r"^[A-Z0-9-]{2,10}$")]
NodeId = Annotated[str, Field(pattern=r"^[a-z]{2}-[a-z0-9-]+$")]
EdgeId = Annotated[str, Field(pattern=r"^[a-z]{2}-[a-z0-9-]+->[a-z]{2}-[a-z0-9-]+$")]
TrafficLevel = Literal["low", "moderate", "heavy"]
ForecasterName = Literal["aerolink-gbm", "cv"]
RouteMethod = Literal["shortest", "aerolink"]
AircraftKind = Literal["demo", "unit", "sim"]
AircraftStatus = Literal["idle", "paired", "flying", "parked"]
Lat = Annotated[float, Field(ge=-90, le=90)]
Lon = Annotated[float, Field(ge=-180, le=180)]
AltM = Annotated[float, Field(ge=-100, le=10000)]
HeadingDeg = Annotated[float, Field(ge=0, lt=360)]
NonNeg = Annotated[float, Field(ge=0)]
Probability = Annotated[float, Field(ge=0, le=1)]
Timestamp = AwareDatetime


class Strict(BaseModel):
    """Unknown fields are errors, types are not coerced (matches additionalProperties: false)."""

    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)


class Message(Strict):
    schema_version: SchemaVersion
    message_id: UUID


# --- telemetry -----------------------------------------------------------------
class Telemetry(Strict):
    """One position report. Single records and batches (``TelemetryPayload``) use the same record."""

    schema_version: SchemaVersion
    aircraft_id: AircraftId
    timestamp: Timestamp
    lat: Lat
    lon: Lon
    alt_m: AltM | None = None
    heading_deg: HeadingDeg
    ground_speed_mps: Annotated[float, Field(ge=0, le=150)]
    vertical_speed_mps: Annotated[float, Field(ge=-50, le=50)] | None = None
    fix: Literal["none", "2d", "3d"] | None = None
    hdop: NonNeg | None = None


class TelemetryPayload(RootModel[Telemetry | Annotated[list[Telemetry], Field(min_length=1, max_length=100)]]):
    """The body of ``POST /api/telemetry``: one record or a batch of 1 to 100."""

    model_config = ConfigDict(strict=True, frozen=True)

    @property
    def records(self) -> list[Telemetry]:
        root = self.root
        return list(root) if isinstance(root, list) else [root]


# --- shared message parts ---------------------------------------------------------
class EtaWindow(Strict):
    time: Timestamp
    p10: Timestamp
    p90: Timestamp


class Cost(Strict):
    """C = T + lambda * P. ``congestion_penalty`` is the engine's bunching_risk, ``lambda_`` its mu_risk_s."""

    model_config = ConfigDict(serialize_by_alias=True, validate_by_name=True, validate_by_alias=True)
    travel_time_s: NonNeg
    congestion_penalty: Probability
    lambda_: NonNeg = Field(alias="lambda")
    total: NonNeg


class SegmentCongestion(Strict):
    """Predicted congestion of one leg of a route at the time the aircraft reaches it."""

    model_config = ConfigDict(serialize_by_alias=True, validate_by_name=True, validate_by_alias=True)
    from_: NodeId = Field(alias="from")
    to: NodeId
    enter_at: Timestamp
    level: TrafficLevel
    expected_aircraft: NonNeg


Waypoint = tuple[Lat, Lon, AltM]


class RouteOption(Strict):
    option_id: UUID
    is_recommended: bool
    is_shortest: bool
    distance_m: NonNeg
    path: Annotated[list[NodeId], Field(min_length=2)]
    waypoints: Annotated[list[Waypoint], Field(min_length=2)]
    eta: EtaWindow
    cost: Cost
    segments: Annotated[list[SegmentCongestion], Field(min_length=1)]
    explanation: Annotated[str, Field(min_length=1, max_length=400)]


class LiveAircraft(Strict):
    id: AircraftId
    callsign: Callsign
    kind: AircraftKind
    lat: Lat
    lon: Lon
    alt_m: AltM
    heading_deg: HeadingDeg
    ground_speed_mps: Annotated[float, Field(ge=0, le=150)]
    status: AircraftStatus
    last_seen: Timestamp


class FlightSummary(Strict):
    id: UUID
    aircraft_id: AircraftId
    path: Annotated[list[NodeId], Field(min_length=2)]
    origin: NodeId
    destination: NodeId
    predicted_eta: Timestamp
    predicted_p10: Timestamp
    predicted_p90: Timestamp
    live_eta: Timestamp | None


class ChosenResult(Strict):
    is_recommended: bool
    is_shortest: bool
    predicted_arrival: Timestamp
    actual_arrival: Timestamp
    travel_time_s: NonNeg


class AlternativeResult(Strict):
    """The same flight simulated on another option. ``role`` says which: the shortest path (the chosen one was the
    recommended), the recommended option (the chosen one was the shortest), the best other (it was both), or the route
    the pilot was flying before accepting an in-flight reroute (``original``)."""

    role: Literal["shortest", "recommended", "next_best", "original"]
    is_recommended: bool
    is_shortest: bool
    travel_time_s: NonNeg
    simulated: Literal[True]


class FlightResult(Strict):
    """After landing: the chosen flight against the same flight simulated on another option (or none)."""

    chosen: ChosenResult
    alternative: AlternativeResult | None
    alternative_reason: Annotated[str, Field(max_length=200)] | None  # why there is no alternative
    difference_s: float | None  # alternative.travel_time_s - chosen.travel_time_s (positive: chosen was faster)

    @model_validator(mode="after")
    def _alternative_matches_reason(self) -> Self:
        if (self.alternative is None) != (self.difference_s is None) or (self.alternative is None) == (
            self.alternative_reason is None
        ):
            raise ValueError("alternative, difference_s and alternative_reason go together")
        return self


# --- route request / response / selection ------------------------------------------
class RouteRequest(Message):
    request_id: UUID
    aircraft_id: AircraftId
    timestamp: Timestamp
    destination_node: NodeId
    traffic_horizon_min: Literal[0, 15, 30] | None = None  # how far ahead traffic is read; None = the whole forecast


class RouteResponse(Message):
    request_id: UUID
    aircraft_id: AircraftId
    status: Literal["ok", "no_route", "error"]
    method: RouteMethod
    forecast_time: Timestamp
    forecaster: ForecasterName
    degraded: bool
    graph_version: Annotated[str, Field(min_length=1)]
    constraints_cycle: Annotated[str, Field(pattern=r"^\d{4}-\d{2}-\d{2}$")]
    reason: Annotated[str, Field(max_length=200)] | None
    options: Annotated[list[RouteOption], Field(max_length=3)]

    @model_validator(mode="after")
    def _status_matches_options(self) -> Self:
        if self.status == "ok" and not self.options:
            raise ValueError("status ok needs at least one option")
        if self.status != "ok" and (self.options or self.reason is None):
            raise ValueError("no_route/error carries a reason and no options")
        return self


class RouteSelection(Message):
    request_id: UUID
    aircraft_id: AircraftId
    option_id: UUID
    timestamp: Timestamp


# --- traffic / flight / snapshots ----------------------------------------------------
class EdgeTraffic(Strict):
    edge: EdgeId
    now: TrafficLevel
    in_15_min: TrafficLevel
    in_30_min: TrafficLevel


class Traffic(Strict):
    schema_version: SchemaVersion
    forecast_time: Timestamp
    edges: Annotated[list[EdgeTraffic], Field(max_length=200)]


class Flight(Strict):
    schema_version: SchemaVersion
    flight_id: UUID
    aircraft_id: AircraftId
    status: Literal["planned", "flying", "landed", "ended"]
    option: RouteOption
    predicted_eta: Timestamp
    live_eta: Timestamp | None
    result: FlightResult | None


class SimInfo(Strict):
    scenario: Annotated[str, Field(min_length=1)]
    state: Annotated[str, Field(min_length=1)]
    sim_time_s: NonNeg


class LiveSnapshot(Strict):
    schema_version: SchemaVersion
    server_time: Timestamp
    forecaster: ForecasterName
    degraded: bool
    sim: SimInfo
    aircraft: list[LiveAircraft]
    flights: list[FlightSummary]
    traffic: Traffic
    flight_results: list[Flight]


class RerouteOffer(Strict):
    """In flight: a faster way to the same destination, found from the corridor speeds flown right now. The new route
    leaves the current one at ``switch_node`` (still ahead of the aircraft); ``path`` is the whole new route, origin to
    destination. Advisory: the pilot accepts or declines (``reroute-decision``)."""

    offer_id: UUID
    flight_id: UUID
    switch_node: NodeId
    path: Annotated[list[NodeId], Field(min_length=2)]
    waypoints: Annotated[list[Waypoint], Field(min_length=2)]
    current_remaining_s: NonNeg  # predicted time to the destination on the current route, from now
    offered_remaining_s: NonNeg  # the same on the offered route
    saving_s: Annotated[float, Field(gt=0)]  # current_remaining_s - offered_remaining_s
    reason: Annotated[str, Field(min_length=1, max_length=200)]  # what makes the current route slow
    explanation: Annotated[str, Field(min_length=1, max_length=400)]  # the offer in one or two plain sentences


class RerouteDecision(Message):
    """The pilot's answer to a ``RerouteOffer`` (``POST /api/flights/{flight_id}/reroute``)."""

    offer_id: UUID
    decision: Literal["accept", "decline"]


class PilotSnapshot(Strict):
    schema_version: SchemaVersion
    server_time: Timestamp
    aircraft: LiveAircraft
    flight: Flight | None
    nearby: Annotated[list[LiveAircraft], Field(max_length=50)]
    route_congestion: list[SegmentCongestion]
    reroute_offer: RerouteOffer | None


# Schema name (contracts/schemas/<name>.schema.json) -> model
MODELS: dict[str, type[BaseModel]] = {
    "telemetry": TelemetryPayload,
    "route-request": RouteRequest,
    "route-response": RouteResponse,
    "route-selection": RouteSelection,
    "traffic": Traffic,
    "flight": Flight,
    "live-snapshot": LiveSnapshot,
    "pilot-snapshot": PilotSnapshot,
    "reroute-decision": RerouteDecision,
}
