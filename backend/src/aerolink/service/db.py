"""Database schema (SQLAlchemy Core). The one Alembic baseline in backend/migrations/ matches it (a test checks).

SQLite only. Timestamps are timezone-aware; SQLite stores them without the zone, so readers treat them as UTC.
"""

from __future__ import annotations

import sqlalchemy as sa

metadata = sa.MetaData()
TS = sa.DateTime(timezone=True)

# Every pairable aircraft: `demo` (a parked simulator aircraft, code derived from PAIRING_SECRET unless rotated) and
# `unit` (the physical unit: a stored code hash and a device token hash for POST /api/telemetry).
aircraft = sa.Table(
    "aircraft",
    metadata,
    sa.Column("id", sa.String(32), primary_key=True),
    sa.Column("callsign", sa.String(10), nullable=False),
    sa.Column("kind", sa.String(8), nullable=False),  # demo | unit
    sa.Column("pairing_hash", sa.String(128)),  # scrypt of the pairing code (hex); null: a demo aircraft's derived code
    sa.Column("salt", sa.String(64)),  # per-aircraft random salt (hex) of pairing_hash
    sa.Column("device_token_hash", sa.String(64)),  # SHA-256 of the device token (units only)
    sa.Column("code_epoch", sa.Integer, nullable=False, server_default="0"),  # demo aircraft: rotation counter
    sa.Column("created_at", TS, nullable=False),
)

# A paired screen's session. Only the SHA-256 of the cookie token is stored.
screen_sessions = sa.Table(
    "screen_sessions",
    metadata,
    sa.Column("token_hash", sa.String(64), primary_key=True),
    sa.Column("aircraft_id", sa.String(32), nullable=False, index=True),
    sa.Column("created_at", TS, nullable=False),
    sa.Column("expires_at", TS, nullable=False),
    sa.Column("disclaimer_ack_version", sa.String(32)),  # null until this screen acknowledged the AI disclaimer
)

route_requests = sa.Table(
    "route_requests",
    metadata,
    sa.Column("request_id", sa.String(36), primary_key=True),
    sa.Column("aircraft_id", sa.String(32), nullable=False, index=True),
    sa.Column("origin", sa.String(64)),  # the node the request starts from; null when refused
    sa.Column("destination", sa.String(64), nullable=False),
    sa.Column("created_at", TS, nullable=False),
    sa.Column("response", sa.JSON, nullable=False),  # the route-response as sent
)

planned_flights = sa.Table(
    "planned_flights",
    metadata,
    sa.Column("flight_id", sa.String(36), primary_key=True),
    sa.Column("aircraft_id", sa.String(32), nullable=False, index=True),
    sa.Column("source", sa.String(8), nullable=False),  # sim (scripted) | pilot (selected by a screen)
    sa.Column("request_id", sa.String(36), nullable=False),
    sa.Column("path", sa.JSON, nullable=False),
    sa.Column("destination", sa.String(64), nullable=False),
    sa.Column("departure_s", sa.Float, nullable=False),  # unix seconds
    sa.Column("eta_by_node", sa.JSON, nullable=False),  # node -> unix seconds (p50)
    sa.Column("option", sa.JSON, nullable=False),  # the chosen route option as served
    sa.Column("predicted_eta_s", sa.Float, nullable=False),  # unix seconds
    sa.Column("status", sa.String(16), nullable=False, index=True),  # planned | flying | landed | ended
    sa.Column("result", sa.JSON),  # landed demo flights: chosen vs the simulated alternative (flight.result)
    sa.Column("landed_at_s", sa.Float),  # unix seconds of the landing
    sa.Column("updated_at", TS, nullable=False),
)

telemetry = sa.Table(
    "telemetry",
    metadata,
    sa.Column("id", sa.BigInteger().with_variant(sa.Integer, "sqlite"), primary_key=True, autoincrement=True),
    sa.Column("aircraft_id", sa.String(32), nullable=False),
    sa.Column("timestamp", TS, nullable=False),
    sa.Column("lat", sa.Float, nullable=False),
    sa.Column("lon", sa.Float, nullable=False),
    sa.Column("alt_m", sa.Float),
    sa.Column("heading_deg", sa.Float, nullable=False),
    sa.Column("ground_speed_mps", sa.Float, nullable=False),
    sa.Index("ix_telemetry_aircraft_time", "aircraft_id", "timestamp"),
)

ACTIVE_STATUSES = ("planned", "flying")
