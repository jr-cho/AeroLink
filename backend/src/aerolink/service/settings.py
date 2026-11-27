"""Runtime configuration from environment variables (12-factor; see .env.example)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

REPO = Path(__file__).resolve().parents[4]


def _flag(value: str | None, default: bool) -> bool:
    if value is None or value == "":
        return default
    return value.strip().lower() not in ("0", "false", "no", "off")


@dataclass(frozen=True)
class Settings:
    database_url: str = "sqlite+aiosqlite:///data/aerolink.db"
    network_file: Path = REPO / "airspace" / "central-fl-v1.geojson"
    model_dir: Path = REPO / "backend" / "models"  # holds aerolink-gbm/; an empty dir gives the cv fallback
    sim_scenario: str = "demo_congestion"
    sim_seed: int | None = None  # None: the scenario's own seed
    sim_enabled: bool = True
    sim_speed: float = 1.0
    forecast_refresh_seconds: float = 10.0
    ws_heartbeat_seconds: float = 5.0
    ws_snapshot_seconds: float = 2.0  # a full snapshot at least this often (and on significant change)
    telemetry_retention_days: float = 7.0
    track_expiry_seconds: float = 60.0  # a non-pairable aircraft silent for longer leaves the live state
    log_level: str = "info"
    pairing_secret: str = ""
    aerolink_site: str = ""
    cookie_secure: bool = True
    ops_admin_password_hash: str = ""
    ops_judge_password_hash: str = ""
    dev_cors: str = ""  # the Vite dev origin (e.g. http://localhost:5173); empty: no CORS
    # Not environment variables: fixed by the product or by the repo layout.
    method: str = "aerolink"  # the planner serves the AI ranking; the shortest path is always an option too
    forecaster: str = "aerolink-gbm"  # a model that cannot be loaded falls back to "cv" (logged, degraded=true)
    graph_version: str = "central-fl-v1"
    constraints_cycle: str = "2026-10-29"
    snap_radius_m: float = 10_000.0
    nearby_radius_m: float = 30_000.0
    bbox_margin_m: float = 10_000.0  # telemetry may lie this far outside the network's bounding box
    scenarios_dir: Path = REPO / "backend" / "scenarios"
    eval_dir: Path = REPO / "backend" / "eval-results"

    def __post_init__(self) -> None:
        if self.method not in ("shortest", "aerolink"):
            raise ValueError(f"unknown route method {self.method!r}: expected 'shortest' or 'aerolink'")
        if self.sim_speed <= 0:
            raise ValueError("SIM_SPEED must be positive")

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> Settings:
        e = os.environ if env is None else env
        d = cls()
        return cls(
            database_url=e.get("DATABASE_URL", d.database_url),
            network_file=Path(e.get("NETWORK_FILE", str(d.network_file))),
            model_dir=Path(e.get("MODEL_DIR", str(d.model_dir))),
            sim_scenario=e.get("SIM_SCENARIO", d.sim_scenario),
            sim_seed=int(e["SIM_SEED"]) if e.get("SIM_SEED") else None,
            sim_enabled=_flag(e.get("SIM_ENABLED"), d.sim_enabled),
            sim_speed=float(e.get("SIM_SPEED", d.sim_speed)),
            forecast_refresh_seconds=float(e.get("FORECAST_REFRESH_SECONDS", d.forecast_refresh_seconds)),
            ws_heartbeat_seconds=float(e.get("WS_HEARTBEAT_SECONDS", d.ws_heartbeat_seconds)),
            telemetry_retention_days=float(e.get("TELEMETRY_RETENTION_DAYS", d.telemetry_retention_days)),
            track_expiry_seconds=float(e.get("TRACK_EXPIRY_SECONDS", d.track_expiry_seconds)),
            log_level=e.get("LOG_LEVEL", d.log_level),
            pairing_secret=e.get("PAIRING_SECRET", ""),
            aerolink_site=e.get("AEROLINK_SITE", ""),
            cookie_secure=_flag(e.get("AEROLINK_COOKIE_SECURE"), True),
            ops_admin_password_hash=e.get("OPS_ADMIN_PASSWORD_HASH", ""),
            ops_judge_password_hash=e.get("OPS_JUDGE_PASSWORD_HASH", ""),
            dev_cors=e.get("DEV_CORS", ""),
        )
