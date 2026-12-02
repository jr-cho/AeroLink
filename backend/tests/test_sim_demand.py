import numpy as np
import pytest

from aerolink.sim.demand import DemandConfig, diurnal_rate_per_hour, sample_next_trip_s

CFG = DemandConfig()


def test_rate_peaks_at_rush_hours_and_is_bounded():
    hours = np.linspace(0, 24, 241)
    rates = [diurnal_rate_per_hour(h, CFG) for h in hours]
    assert min(rates) >= CFG.off_peak_rate_per_hour - 1e-12
    assert max(rates) <= CFG.peak_rate_per_hour + 1e-12
    assert diurnal_rate_per_hour(8, CFG) == pytest.approx(CFG.peak_rate_per_hour)
    assert diurnal_rate_per_hour(18, CFG) == pytest.approx(CFG.peak_rate_per_hour)
    assert diurnal_rate_per_hour(3, CFG) < diurnal_rate_per_hour(7, CFG) < diurnal_rate_per_hour(8, CFG)


def test_rate_wraps_around_midnight():
    cfg = DemandConfig(morning_peak_hour=23.5)
    assert diurnal_rate_per_hour(0.5, cfg) == pytest.approx(diurnal_rate_per_hour(22.5, cfg))


def test_sampled_trips_are_increasing_and_after_now():
    rng = np.random.default_rng(0)
    t = 0.0
    for _ in range(200):
        nt = sample_next_trip_s(t, 7.0, rng, CFG)
        assert nt is not None and nt > t
        t = nt


def test_sampled_rate_matches_diurnal_profile():
    """Count trips over many simulated days: peak hour busier than 3 am, and the
    peak-hour count matches the configured rate within statistical tolerance."""
    rng = np.random.default_rng(1)
    counts = np.zeros(24)
    t, days = 0.0, 1000
    while True:
        t = sample_next_trip_s(t, 0.0, rng, CFG)
        if t is None or t >= days * 86400:
            break
        counts[int(t / 3600) % 24] += 1
    per_hour = counts / days
    expected = [np.mean([diurnal_rate_per_hour(h + f, CFG) for f in np.linspace(0, 1, 61)]) for h in range(24)]
    for h in range(24):
        assert per_hour[h] == pytest.approx(expected[h], rel=0.15), h
    assert per_hour[8] > 3 * per_hour[2]


def test_start_hour_shifts_profile():
    """t=0 at 08:00 local is peak; t=0 at 03:00 is off-peak."""

    def first_hour_count(start):
        rng = np.random.default_rng(2)
        n = 0
        for _ in range(400):
            t = sample_next_trip_s(0.0, start, rng, CFG)
            n += t is not None and t < 3600
        return n

    assert first_hour_count(8.0) > 2 * first_hour_count(3.0)


def test_zero_demand_never_generates_trips():
    cfg = DemandConfig(peak_rate_per_hour=0.0, off_peak_rate_per_hour=0.0)
    assert sample_next_trip_s(0.0, 8.0, np.random.default_rng(0), cfg) is None


def test_horizon_limits_search():
    cfg = DemandConfig(peak_rate_per_hour=1e-6, off_peak_rate_per_hour=0.0)
    assert sample_next_trip_s(0.0, 8.0, np.random.default_rng(0), cfg, horizon_s=1.0) is None


@pytest.mark.parametrize(
    "kwargs",
    [
        {"peak_rate_per_hour": -1},
        {"off_peak_rate_per_hour": -1},
        {"peak_rate_per_hour": 0.1, "off_peak_rate_per_hour": 0.5},
        {"peak_width_h": 0},
        {"return_home_probability": 1.5},
    ],
)
def test_invalid_demand_config(kwargs):
    with pytest.raises(ValueError):
        DemandConfig(**kwargs)
