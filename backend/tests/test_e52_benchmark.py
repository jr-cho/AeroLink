"""E5.2: day split, real-data samples, benchmark CLI (no downloads)."""

import json
from pathlib import Path

import numpy as np
import pytest

from aerolink.realdata.benchmark import main
from aerolink.realdata.samples import build_position_samples, list_days, split_days
from aerolink.realdata.synthetic_days import make_days


@pytest.fixture(scope="module")
def fake_days(tmp_path_factory) -> Path:
    out = tmp_path_factory.mktemp("adsblol")
    make_days(out, days=4, flights_per_day=6)
    return out


def test_split_is_by_day_and_chronological():
    train, test = split_days(["2026-01-03", "2026-01-01", "2026-01-02", "2026-01-04"])
    assert train == ["2026-01-01", "2026-01-02", "2026-01-03"] and test == ["2026-01-04"]
    with pytest.raises(ValueError):
        split_days(["2026-01-01"])


def test_samples_have_history_and_future(fake_days: Path):
    days = list_days(fake_days)
    s = build_position_samples(days[:1], fake_days)
    assert len(s) > 0
    assert s.history.shape[1:] == (60, 3)
    assert s.future.shape[1:] == (4, 3)
    assert set(s.vehicle) <= {"rotor", "light"}
    assert np.isfinite(s.future[:, 0, 0]).all()  # 30 s ahead always exists


def test_benchmark_cv_writes_results(fake_days: Path, tmp_path: Path):
    out = tmp_path / "e52.json"
    assert main(["--data", str(fake_days), "--forecasters", "cv", "--out", str(out)]) == 0
    report = json.loads(out.read_text())
    rows = report["results"]["cv"]
    assert [r["horizon_s"] for r in rows] == [30, 60, 120, 300]
    assert rows[0]["fde_mean_m"] < rows[-1]["fde_mean_m"]  # error grows with horizon
    assert "ODbL" in report["attribution"]
