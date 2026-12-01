"""Contracts v5 route response (EPIC-03): the engine's cost terms mapped to ``route-response`` options.

``Planner.plan_v5`` is the reference mapping the new service (EPIC-04) calls. Everything here uses the ``cv``
forecaster so it does not depend on the trained model; the GBM path is covered in test_e53_gbm.py.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest
from conftest import validator
from helpers import NOON, planned_flights

from aerolink.contracts import RouteResponse
from aerolink.network import Network
from aerolink.service.planner import Planner, ts
from aerolink.service.settings import Settings
from aerolink.sim.state import FlightPlan

ORIGIN, DEST = "ev-lal", "ev-orl"


def _plan(
    planner: Planner,
    planned: list[FlightPlan],
    *,
    origin: str | None = ORIGIN,
    destination: str = DEST,
    now: datetime | None = None,
) -> RouteResponse:
    return planner.plan_v5(
        request_id=uuid4(),
        aircraft_id="demo-01",
        origin=origin,
        destination=destination,
        now=now or ts(NOON.timestamp()),
        planned=planned,
    )


def _checked(resp: RouteResponse) -> dict:
    data = resp.model_dump(mode="json")
    assert not list(validator("route-response").iter_errors(data))  # the schema accepts it ...
    RouteResponse.model_validate_json(resp.model_dump_json())  # ... and the model reads it back
    return data


@pytest.mark.parametrize("method", ["aerolink", "shortest"])
def test_options_carry_the_cost_terms_the_ui_explains(fl_network: Network, method: str):
    planner = Planner(fl_network, Settings(method=method, forecaster="cv"))
    t = NOON.timestamp()
    resp = _plan(planner, planned_flights(fl_network, t))
    data = _checked(resp)
    assert resp.status == "ok" and resp.method == method and resp.forecaster == "cv" and resp.degraded is False
    options = resp.options
    assert 1 <= len(options) <= 3
    assert [o.is_recommended for o in options] == [True] + [False] * (len(options) - 1)  # best first
    assert sum(o.is_shortest for o in options) == 1  # the baseline is always there, once
    shortest = fl_network.shortest_paths(ORIGIN, DEST, k=1)[0]
    assert next(o for o in options if o.is_shortest).path == shortest
    for o in options:
        c = o.cost
        assert c.total == pytest.approx(c.travel_time_s + c.lambda_ * c.congestion_penalty)
        assert o.distance_m == pytest.approx(fl_network.route_length_m(o.path))
        assert o.eta.p10 <= o.eta.time <= o.eta.p90
        assert o.eta.time.timestamp() - t >= c.travel_time_s - 1.0  # arrival = now + T (the window is around it)
        assert [s.to for s in o.segments] == o.path[1:] and [s.from_ for s in o.segments] == o.path[:-1]
        assert o.segments[0].enter_at == ts(t)
        enters = [s.enter_at for s in o.segments]
        assert enters == sorted(enters)
        assert o.explanation and "\n" not in o.explanation
    assert all(o["cost"].keys() == {"travel_time_s", "congestion_penalty", "lambda", "total"} for o in data["options"])
    if method == "shortest":  # the baseline predicts no waits and no risk
        assert all(o.cost.lambda_ == 0 and o.cost.congestion_penalty == 0 for o in options)
    else:
        assert all(o.cost.lambda_ == 600.0 for o in options)  # the engine's default mu_risk_s


def test_lambda_and_congestion_penalty_are_the_engines_mu_and_bunching_risk(fl_network: Network):
    planner = Planner(fl_network, Settings(method="aerolink", forecaster="cv"))
    t = NOON.timestamp()
    planned = planned_flights(fl_network, t)
    resp = _plan(planner, planned)
    engine = planner.engine
    engine.snapshot = planned
    ranked = engine.request_routes(ORIGIN, DEST, t, planned)
    assert [o.path for o in resp.options][: len(ranked)] == [o.path for o in ranked][: len(resp.options)]
    for mine, theirs in zip(resp.options, ranked, strict=False):
        assert mine.cost.congestion_penalty == pytest.approx(theirs.bunching_risk)
        assert mine.cost.lambda_ == pytest.approx(theirs.cost_terms["mu"])
        assert mine.cost.total == pytest.approx(theirs.total_predicted_s)


def test_recommended_explanation_is_the_pinned_template_text(fl_network: Network):
    """Same text the pre-v5 ``summary`` carried (the pre-v5 pinned summary): only the field name changed."""
    planner = Planner(fl_network, Settings(forecaster="cv"))
    t = NOON.timestamp()
    planned = planned_flights(fl_network, t)
    # EPIC-08 A14: the engine no longer offers routes one charge cannot fly, so ev-lal to ev-orl (whose 136 km and
    # 150 km options do not fit) has one option. Re-pinned on ev-lal to ev-water-st, whose two options both fit; the
    # template text is the same ("... The next option takes 10 min longer."). Old pin: "about 28 min to Orlando
    # Executive Airport".
    resp = _plan(planner, planned, destination="ev-water-st")
    assert resp.options[0].explanation == (
        "Recommended route: about 18 min to Water Street (Downtown Tampa), low traffic. "
        "The next option takes 10 min longer."
    )
    assert all(o.explanation.startswith(("Shortest path:", "Alternative:")) for o in resp.options[1:])


def test_the_response_is_deterministic_apart_from_ids(fl_network: Network):
    planner = Planner(fl_network, Settings(forecaster="cv"))
    planned = planned_flights(fl_network, NOON.timestamp())

    def strip(resp: RouteResponse) -> dict:
        d = resp.model_dump(mode="json")
        d.pop("message_id"), d.pop("request_id")
        for o in d["options"]:
            o.pop("option_id")
        return d

    assert strip(_plan(planner, planned)) == strip(_plan(planner, planned))


def test_a_cv_stand_in_for_a_missing_gbm_model_is_marked_degraded(fl_network: Network, tmp_path: Path):
    planner = Planner(fl_network, Settings(model_dir=tmp_path, forecaster="aerolink-gbm"))
    resp = _plan(planner, [])
    _checked(resp)
    assert resp.forecaster == "cv" and resp.degraded is True


@pytest.mark.parametrize(
    ("origin", "destination", "reason"),
    [
        (ORIGIN, "no-such-node", "unknown destination"),
        (ORIGIN, "hp-61fl", "not a site an aircraft can fly to"),
        (None, DEST, "no position fix"),
        (DEST, DEST, "already at the destination"),
    ],
)
def test_no_route_carries_a_reason_and_no_options(
    fl_network: Network, origin: str | None, destination: str, reason: str
):
    resp = _plan(Planner(fl_network, Settings(forecaster="cv")), [], origin=origin, destination=destination)
    _checked(resp)
    assert resp.status == "no_route" and resp.options == [] and reason in (resp.reason or "")


def test_congestion_at_arrival_follows_the_traffic_forecast(fl_network: Network):
    """A busy corridor shows up as a higher level on the segments an aircraft reaches while it is busy."""
    planner = Planner(fl_network, Settings(method="shortest", forecaster="cv"))
    t = NOON.timestamp()
    empty = _plan(planner, [])
    busy = _plan(planner, planned_flights(fl_network, t, n=6))
    assert all(s.level == "low" and s.expected_aircraft == 0 for o in empty.options for s in o.segments)
    assert any(s.expected_aircraft > 0 for o in busy.options for s in o.segments)
    later = _plan(planner, planned_flights(fl_network, t, n=6), now=ts(t) + timedelta(hours=3))
    assert all(s.expected_aircraft == 0 for o in later.options for s in o.segments)  # nothing is planned that late
