"""Characterization (EPIC-01). Pins behaviour that must survive simplification. Allowed to change only by EPIC-03
(one aircraft type and retrain) or EPIC-08 (λ/scoring) with old→new values recorded in the epic report.

GBM inference: backend/models/aerolink-gbm asked for the ETA of 5 fixed inputs (route, origin time, local hour,
traffic ahead, speed). p50 is pinned to ±1 s (golden/gbm_predictions.json). EPIC-03 retrains the model without the
vehicle feature and must record old→new p50 values here.
"""

import pytest
from _support import GBM_DIR, gbm_predictions, load_golden, load_network

from aerolink.forecast.gbm import GBMForecaster
from aerolink.network import Network


@pytest.fixture(scope="module")
def net() -> Network:
    return load_network()


def test_model_files_exist():
    assert (GBM_DIR / "model.joblib").exists() and (GBM_DIR / "manifest.json").exists()


def test_gbm_loads_and_is_named(net: Network):
    assert GBMForecaster.load(net, GBM_DIR).name == "aerolink-gbm"


def test_p50_matches_golden_within_one_second(net: Network):
    golden = load_golden("gbm_predictions.json")["predictions"]
    now = gbm_predictions(net)
    assert [g["input"] for g in golden] == [n["input"] for n in now]
    for got, want in zip(now, golden, strict=True):
        assert got["eta_p50"] == pytest.approx(want["eta_p50"], abs=1.0), want["input"]


def test_quantiles_are_ordered(net: Network):
    for r in gbm_predictions(net):
        assert 0 < r["eta_p10"] <= r["eta_p50"] <= r["eta_p90"], r["input"]
