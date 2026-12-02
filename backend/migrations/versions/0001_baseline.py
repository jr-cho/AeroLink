"""baseline: aircraft, screen_sessions, route_requests, planned_flights, telemetry

Revision ID: 0001
Revises:
"""

import sqlalchemy as sa
from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

TS = sa.DateTime(timezone=True)


def upgrade() -> None:
    op.create_table(
        "aircraft",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("callsign", sa.String(10), nullable=False),
        sa.Column("kind", sa.String(8), nullable=False),
        sa.Column("pairing_hash", sa.String(128)),
        sa.Column("salt", sa.String(64)),
        sa.Column("device_token_hash", sa.String(64)),
        sa.Column("code_epoch", sa.Integer, nullable=False, server_default="0"),
        sa.Column("created_at", TS, nullable=False),
    )
    op.create_table(
        "screen_sessions",
        sa.Column("token_hash", sa.String(64), primary_key=True),
        sa.Column("aircraft_id", sa.String(32), nullable=False),
        sa.Column("created_at", TS, nullable=False),
        sa.Column("expires_at", TS, nullable=False),
        sa.Column("disclaimer_ack_version", sa.String(32)),
    )
    op.create_index("ix_screen_sessions_aircraft_id", "screen_sessions", ["aircraft_id"])
    op.create_table(
        "route_requests",
        sa.Column("request_id", sa.String(36), primary_key=True),
        sa.Column("aircraft_id", sa.String(32), nullable=False),
        sa.Column("origin", sa.String(64)),
        sa.Column("destination", sa.String(64), nullable=False),
        sa.Column("created_at", TS, nullable=False),
        sa.Column("response", sa.JSON, nullable=False),
    )
    op.create_index("ix_route_requests_aircraft_id", "route_requests", ["aircraft_id"])
    op.create_table(
        "planned_flights",
        sa.Column("flight_id", sa.String(36), primary_key=True),
        sa.Column("aircraft_id", sa.String(32), nullable=False),
        sa.Column("source", sa.String(8), nullable=False),
        sa.Column("request_id", sa.String(36), nullable=False),
        sa.Column("path", sa.JSON, nullable=False),
        sa.Column("destination", sa.String(64), nullable=False),
        sa.Column("departure_s", sa.Float, nullable=False),
        sa.Column("eta_by_node", sa.JSON, nullable=False),
        sa.Column("option", sa.JSON, nullable=False),
        sa.Column("predicted_eta_s", sa.Float, nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("result", sa.JSON),
        sa.Column("landed_at_s", sa.Float),
        sa.Column("updated_at", TS, nullable=False),
    )
    op.create_index("ix_planned_flights_aircraft_id", "planned_flights", ["aircraft_id"])
    op.create_index("ix_planned_flights_status", "planned_flights", ["status"])
    op.create_table(
        "telemetry",
        sa.Column("id", sa.BigInteger().with_variant(sa.Integer, "sqlite"), primary_key=True, autoincrement=True),
        sa.Column("aircraft_id", sa.String(32), nullable=False),
        sa.Column("timestamp", TS, nullable=False),
        sa.Column("lat", sa.Float, nullable=False),
        sa.Column("lon", sa.Float, nullable=False),
        sa.Column("alt_m", sa.Float),
        sa.Column("heading_deg", sa.Float, nullable=False),
        sa.Column("ground_speed_mps", sa.Float, nullable=False),
    )
    op.create_index("ix_telemetry_aircraft_time", "telemetry", ["aircraft_id", "timestamp"])


def downgrade() -> None:
    for table in ("telemetry", "planned_flights", "route_requests", "screen_sessions", "aircraft"):
        op.drop_table(table)
