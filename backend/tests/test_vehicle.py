"""Tests for the one aircraft type's performance config (PLAN-Simplify D7)."""

import dataclasses

import pytest

from aerolink.vehicle import DEFAULT_FLEET_COUNT, VEHICLE, VehicleCfg


def test_vehicle_parameters():
    assert VEHICLE.cruise_speed_mps == 60.0
    assert VEHICLE.range_m == 160_000.0
    assert VEHICLE.min_cruise_speed_mps < VEHICLE.cruise_speed_mps < VEHICLE.max_cruise_speed_mps


def test_cruise_drain_is_calibrated_so_a_max_range_trip_uses_a_full_battery():
    used = VEHICLE.range_m * VEHICLE.cruise_soc_per_m + VEHICLE.transition_soc
    assert used == pytest.approx(1.0)


def test_default_fleet_count():
    assert DEFAULT_FLEET_COUNT == 7


def test_config_is_immutable():
    with pytest.raises(dataclasses.FrozenInstanceError):
        VEHICLE.range_m = 1.0  # ty: ignore[invalid-assignment]
    assert isinstance(VEHICLE, VehicleCfg)
