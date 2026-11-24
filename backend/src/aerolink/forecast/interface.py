"""Forecaster interface for position and arrival-time heads. Forecasters return quantile predictions: lateral
displacement (m east/north) over short horizons, and along-route progress and per-node arrival times over 5-45 min."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class PositionPrediction:
    """Predicted position offset at a single horizon: displacement from the current position along the
    UTM 17N axes in metres, ``up_m`` positive upward."""

    horizon_s: int
    east_p10: float
    east_p50: float
    east_p90: float
    north_p10: float
    north_p50: float
    north_p90: float
    up_p10: float
    up_p50: float
    up_p90: float


@dataclass(frozen=True)
class NodeEta:
    """Arrival-time prediction for one node on the route."""

    node: str
    eta_p10: float
    eta_p50: float
    eta_p90: float


@dataclass(frozen=True)
class EtaPrediction:
    """ETA predictions along a candidate path, indexed by node."""

    path: list[str]
    origin_t_s: float
    etas: list[NodeEta]


class Forecaster(Protocol):
    """Pluggable trajectory forecaster."""

    @property
    def name(self) -> str:
        """Short identifier, e.g. ``cv`` or ``aerolink-gbm``."""
        ...

    def predict_position(
        self,
        track: list[tuple[float, float, float]],
        t_s: float,
        horizons_s: list[int] | None = None,
    ) -> list[PositionPrediction]:
        """Position predictions per horizon. ``track`` is 1 Hz ``(lat, lon, alt_msl_m)``, oldest first."""
        ...

    def predict_eta(
        self,
        path: list[str],
        origin_t_s: float,
        track: list[tuple[float, float, float]] | None = None,
        current_speed_mps: float | None = None,
    ) -> EtaPrediction:
        """Per-node ETA quantiles for the candidate path. ``track`` is optional recent 1 Hz history and
        ``current_speed_mps`` the latest along-track ground speed."""
        ...
