"""B5 fix: a proposal is always a real, different route, judged against the stretch still ahead, and its gain compares
like with like (the new option and the current route estimated by the same scorer at the same moment)."""

from __future__ import annotations

from pathlib import Path

import pytest
from test_u1_reroute import aio, build

from aerolink.network import Network
from aerolink.service import reroute
from aerolink.service.reroute import _conflict_ahead, _remaining, _route_end, _route_path, same_as_ahead


def test_a_conflict_place_already_behind_the_flight_is_not_ahead():
    ahead = ["wp-i4-i75", "wp-plant-city", "wp-lakeland"]
    assert _conflict_ahead(ahead, "wp-plant-city", None)
    assert not _conflict_ahead(ahead, "wp-downtown-tampa", None)  # passed
    assert _conflict_ahead(ahead, None, ["wp-lakeland", "wp-plant-city"])  # either direction
    assert not _conflict_ahead(ahead, None, ["wp-i4-i75", "wp-downtown-tampa"])
    assert not _conflict_ahead(ahead, None, None)


@aio
async def test_a_conflict_on_an_already_passed_node_makes_no_proposal(tmp_path: Path, fl_network: Network):
    s = await build(tmp_path, fl_network)
    (f,) = [x for x in reroute._live_flights(s.svc) if x.aircraft_id == s.flight["aircraft_id"]]
    t0 = s.clock().timestamp()
    from_node = s.svc.planner.next_node(
        f.plan.path, *[getattr(s.svc._fresh_track(f.aircraft_id).last.position, k) for k in ("lat", "lon")]
    )
    behind = f.plan.path[: f.plan.path.index(from_node)]
    assert behind, "the test needs a node the flight has already passed"
    row, outcome = await reroute._conflict_proposal(s.svc, f, {"node": behind[0], "edge": None, "flights": []}, t0)
    assert row is None and outcome == "conflict_already_passed"
    assert await s.svc.store.reroutes_where(None) == []


@aio
async def test_an_option_equal_to_the_current_path_is_never_proposed(tmp_path: Path, fl_network: Network):
    s = await build(tmp_path, fl_network)
    own = s.resp.routes[0]  # the route the flight flies
    assert same_as_ahead(_route_path(s.origin, own), _remaining(s.flight["path"], s.origin))
    row = await reroute._insert(s.svc, s.flight, s.origin, own, trigger="faster", conflict=None, min_gain_s=-1e18)
    assert row is None
    only_own = s.resp.model_copy(update={"routes": [own]})
    assert await reroute.from_suggestion(s.svc, s.flight | {"status": "active"}, only_own, s.origin) is None
    # a different option is still proposed
    row = await reroute._insert(s.svc, s.flight, s.origin, s.alt, trigger="faster", conflict=None, min_gain_s=-1e18)
    assert row is not None and row["proposed"]["path"] != s.flight["path"]


@aio
async def test_the_gain_compares_like_with_like_not_a_stored_estimate(
    tmp_path: Path, fl_network: Network, monkeypatch: pytest.MonkeyPatch
):
    s = await build(tmp_path, fl_network)
    t0 = s.clock().timestamp()
    current_now = t0 + 5000.0
    seen: list[tuple[str, float]] = []

    def predict(flight, vehicle_type, planned, from_node, t_s):
        seen.append((from_node, t_s))
        return (current_now - 60, current_now, current_now + 60)

    monkeypatch.setattr(s.svc.planner, "predict_arrival", predict)
    s.svc.eta_state[s.flight["flight_id"]] = {"eta_p50": t0 + 99999.0}  # an old stored estimate must not be used
    row = await reroute._insert(s.svc, s.flight, s.origin, s.alt, trigger="faster", conflict=None, min_gain_s=-1e18)
    assert row is not None
    assert seen == [(s.origin, t0)]  # estimated now, from the same node, by the scorer
    assert row["current"]["eta_s"] == current_now
    assert row["gain_s"] == pytest.approx(current_now - _route_end(s.alt, t0), abs=0.1)
    assert _route_end(s.alt, t0) == t0 + s.alt.est_time_s + s.alt.expected_wait_s
