"""Access: Ops login, QR pairing, device tokens, the disclaimers, and the access matrix over every endpoint."""

from __future__ import annotations

import io
import json
import re
import subprocess
import sys
import time
from contextlib import redirect_stdout
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import httpx
import pytest
from conftest import MakeSettings, ops_login, portal_of
from fastapi.testclient import TestClient
from helpers import route_request, same_loop, tel

from aerolink.service import auth, devices, disclaimer, pairing
from aerolink.service.app import create_app
from aerolink.service.settings import Settings

BACKEND = Path(__file__).resolve().parents[1]
SECRET = "test-pairing-secret-0123456789"


# ---------------------------------------------------------------------------------------------- Ops login
def test_both_ops_users_log_in_and_out(client: TestClient, ops_passwords: dict[str, str]):
    assert client.get("/api/auth/me").status_code == 401
    for user in ("Admin", "Judge"):
        r = client.post("/api/auth/login", json={"username": user, "password": ops_passwords[user]})
        assert r.status_code == 200 and r.json()["username"] == user
        assert "aerolink_ops" in r.cookies
        assert client.get("/api/auth/me").json()["name"] == user
        assert client.post("/api/auth/logout").status_code == 200
        assert client.get("/api/auth/me").status_code == 401  # logout cleared the session


def test_login_cookie_flags(make_settings: MakeSettings, ops_passwords: dict[str, str]):
    with TestClient(create_app(make_settings(cookie_secure=True)), base_url="https://testserver") as c:
        r = c.post("/api/auth/login", json={"username": "Admin", "password": ops_passwords["Admin"]})
        cookie = r.headers["set-cookie"].lower()
        assert "httponly" in cookie and "secure" in cookie and "samesite=strict" in cookie and "max-age=43200" in cookie


@pytest.mark.parametrize(
    "body",
    [
        {"username": "Admin", "password": "wrong-password"},
        {"username": "Nobody", "password": "wrong-password"},
        {"username": "admin", "password": ""},
    ],
)
def test_a_wrong_login_is_the_same_401(client: TestClient, body: dict):
    r = client.post("/api/auth/login", json=body)
    assert r.status_code == 401 and r.json()["detail"]["error"] == "invalid_login"


def test_the_sixth_wrong_attempt_is_a_429(client: TestClient):
    codes = [
        client.post("/api/auth/login", json={"username": "Judge", "password": f"nope-{i}"}).status_code
        for i in range(6)
    ]
    assert codes == [401] * 5 + [429]


def test_a_missing_or_malformed_hash_cannot_log_in(make_settings: MakeSettings, ops_passwords: dict[str, str]):
    s = make_settings(ops_judge_password_hash="", ops_admin_password_hash="scrypt:zz:zz")
    with TestClient(create_app(s)) as c:
        for user in ("Admin", "Judge"):
            r = c.post("/api/auth/login", json={"username": user, "password": ops_passwords[user]})
            assert r.status_code == 401 and r.json()["detail"]["error"] == "invalid_login"
        assert c.get("/readyz").json()["ops_users_configured"] == []


def test_readyz_lists_the_configured_ops_users(make_settings: MakeSettings):
    with TestClient(create_app(make_settings(ops_judge_password_hash=""))) as c:
        body = c.get("/readyz").json()
    assert body["ops_users_configured"] == ["Admin"]
    assert "hash" not in str(body).lower() and "scrypt" not in str(body)


def test_startup_warns_once_about_unconfigured_users(make_settings: MakeSettings, caplog: pytest.LogCaptureFixture):
    with (
        caplog.at_level("WARNING", logger="aerolink.auth"),
        TestClient(create_app(make_settings(ops_judge_password_hash=""))),
    ):
        pass
    msgs = [r.getMessage() for r in caplog.records if r.name == "aerolink.auth"]
    assert len(msgs) == 1 and "Judge" in msgs[0]


def test_ops_sessions_are_in_memory_and_ack_once(client: TestClient, ops_passwords: dict[str, str]):
    ops_login(client, ops_passwords)
    assert client.get("/api/auth/me").json()["disclaimer_ack_version"] is None
    assert client.post("/api/auth/ack", json={"version": disclaimer.DISCLAIMER_VERSION}).status_code == 204
    assert client.get("/api/auth/me").json()["disclaimer_ack_version"] == disclaimer.DISCLAIMER_VERSION
    assert client.post("/api/auth/ack", json={}).status_code == 422
    client.post("/api/auth/logout")
    ops_login(client, ops_passwords)  # a new login acknowledges again
    assert client.get("/api/auth/me").json()["disclaimer_ack_version"] is None


def test_the_ack_is_logged_with_the_ops_username(client: TestClient, ops_passwords: dict[str, str], caplog):
    ops_login(client, ops_passwords, "Judge")
    with caplog.at_level("INFO", logger="aerolink.audit"):
        client.post("/api/auth/ack", json={"version": "x"})
    assert any("acknowledged by Judge" in r.getMessage() for r in caplog.records)


# ---------------------------------------------------------------------------------------------- the hash CLI
HASH_RE = re.compile(r"^scrypt:[0-9a-f]+:[0-9a-f]+$")


def test_hash_cli_stdin_prints_only_the_hash():
    pw = "a-throwaway-password-" + uuid4().hex
    out = subprocess.run(
        [sys.executable, "-m", "aerolink.service.auth", "hash", "--stdin"],
        input=pw + "\n", capture_output=True, text=True, cwd=BACKEND, check=True,
    )  # fmt: skip
    assert HASH_RE.match(out.stdout.strip()) and out.stdout.count("\n") == 1
    assert pw not in out.stdout and pw not in out.stderr
    assert auth.verify_password(pw, out.stdout.strip()) and not auth.verify_password(pw + "x", out.stdout.strip())
    assert "$" not in out.stdout


def test_hash_cli_stdin_needs_a_password():
    r = subprocess.run(
        [sys.executable, "-m", "aerolink.service.auth", "hash", "--stdin"],
        input="",
        capture_output=True,
        text=True,
        cwd=BACKEND,
    )
    assert r.returncode != 0 and r.stdout == ""


def test_hash_cli_interactive_asks_twice_and_must_match(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    answers = iter(["same-password-1", "same-password-1"])
    monkeypatch.setattr(auth.getpass, "getpass", lambda prompt="": next(answers))
    buf = io.StringIO()
    with redirect_stdout(buf):
        auth.main(["hash"])
    assert HASH_RE.match(buf.getvalue().strip()) and "same-password-1" not in buf.getvalue()
    answers2 = iter(["one", "two"])
    monkeypatch.setattr(auth.getpass, "getpass", lambda prompt="": next(answers2))
    with pytest.raises(SystemExit):
        auth.main(["hash"])


def test_hash_cli_has_no_password_argument():
    with pytest.raises(SystemExit):
        auth.main(["hash", "secret-as-argument"])


def test_no_password_literal_in_the_backend_source():
    pat = re.compile(r"password\s*=\s*['\"][^'\"]+")
    hits = [
        f"{p}:{i}: {line.strip()}"
        for p in (BACKEND / "src").rglob("*.py")
        for i, line in enumerate(p.read_text().splitlines(), 1)
        if pat.search(line)
    ]
    assert hits == []


def test_no_removed_feature_is_left_in_the_source():
    banned = re.compile(
        r"mqtt|mosquitto|aiomqtt|clearance|watchdog|asyncpg|postgres|forward_auth|operators", re.I
    )  # "reroute" is allowed again: the in-flight reroute offer came back as a pilot-decided feature (2026-12-02)
    legacy = re.compile(r"vehicle_type|VehicleType|medical", re.I)
    src = BACKEND / "src"
    # not scanned: airspace/ (offline Class B "clearance route" tooling, D9), the legally required disclaimer wording
    # ("clearance") and one sim/physics.py comment (EPIC-03's frozen file)
    skip = {"disclaimer.py", "physics.py"}
    bad = [
        p.name
        for p in src.rglob("*.py")
        if "airspace" not in p.parts and p.name not in skip and banned.search(p.read_text())
    ]
    bad += [p.name for p in src.rglob("*.py") if "airspace" not in p.parts and legacy.search(p.read_text())]
    assert bad == []


# ---------------------------------------------------------------------------------------------- pairing
def pair(c: TestClient, aircraft_id: str, code: str):
    return c.post("/api/pair", json={"aircraft_id": aircraft_id, "code": code})


def test_the_qr_encodes_the_pairing_url_and_the_code_pairs(client: TestClient, ops_passwords: dict[str, str]):
    ops_login(client, ops_passwords)
    r = client.get("/api/aircraft/demo-01/qr")
    assert r.status_code == 200 and r.headers["content-type"].startswith("image/svg+xml")
    assert r.headers["cache-control"] == "no-store"
    code = devices.demo_code(SECRET, "demo-01")
    assert r.text == devices.qr_svg(f"https://aerolink.test/device/demo-01?code={code}")
    screen = same_loop(client)
    p = pair(screen, "demo-01", code)
    assert p.status_code == 200 and p.json()["aircraft_id"] == "demo-01"
    assert "aerolink_pilot" in p.cookies and screen.get("/api/pilot/me").json()["aircraft_id"] == "demo-01"
    assert (
        pair(same_loop(client), "demo-01", code.lower()[:5] + "-" + code.lower()[5:]).status_code == 200
    )  # typed by hand


def test_a_wrong_code_and_an_unknown_aircraft_are_the_same_401(client: TestClient):
    a = pair(client, "demo-01", "AAAAAAAAAA")
    b = pair(client, "nope-99", "AAAAAAAAAA")
    assert a.status_code == b.status_code == 401 and a.json() == b.json()
    assert a.json()["detail"]["error"] == "invalid_code"


def test_the_pairing_rate_limit(client: TestClient):
    codes = [pair(client, "demo-02", f"BADCODE{i:03d}").status_code for i in range(6)]
    assert codes == [401] * 5 + [429]
    assert pair(client, "demo-02", devices.demo_code(SECRET, "demo-02")).status_code == 429  # even the right one waits


def test_rotate_signs_screens_out_and_the_old_code_stops_working(client: TestClient, ops_passwords: dict[str, str]):
    old = devices.demo_code(SECRET, "demo-01")
    screen = same_loop(client)
    assert pair(screen, "demo-01", old).status_code == 200
    ops_login(client, ops_passwords)
    assert client.get("/api/aircraft").json()[0]["paired_screens"] == 1
    r = client.post("/api/aircraft/demo-01/rotate-code")
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    new = r.json()["code"]
    assert new == devices.demo_code(SECRET, "demo-01", 1)
    assert (
        new != old
        and r.json()["url"] == f"https://aerolink.test/device/demo-01?code={new}"
        and "<svg" in r.json()["qr_svg"]
    )
    assert screen.get("/api/pilot/me").status_code == 401  # signed out
    assert pair(same_loop(client), "demo-01", old).status_code == 401
    assert pair(same_loop(client), "demo-01", new).status_code == 200
    qr = client.get("/api/aircraft/demo-01/qr")  # reloading the QR shows the new code
    assert qr.status_code == 200 and qr.text == devices.qr_svg(f"https://aerolink.test/device/demo-01?code={new}")
    row = next(a for a in client.get("/api/aircraft").json() if a["id"] == "demo-01")
    assert row["pairing_url"] == f"https://aerolink.test/device/demo-01?code={new}"
    assert client.post("/api/aircraft/nope/rotate-code").status_code == 404


def test_a_demo_aircrafts_code_is_the_same_after_a_restart(make_settings: MakeSettings):
    s = make_settings()
    with TestClient(create_app(s)) as c:
        assert pair(c, "demo-03", devices.demo_code(SECRET, "demo-03")).status_code == 200
    with TestClient(create_app(s)) as c2:  # same database, same PAIRING_SECRET
        assert pair(c2, "demo-03", devices.demo_code(SECRET, "demo-03")).status_code == 200
    other = make_settings(pairing_secret="another-secret-entirely-0000", database_url=s.database_url + "2")
    with TestClient(create_app(other)) as c3:
        assert pair(c3, "demo-03", devices.demo_code(SECRET, "demo-03")).status_code == 401


def test_a_rotated_demo_code_survives_a_restart(make_settings: MakeSettings, ops_passwords: dict[str, str]):
    s = make_settings()
    with TestClient(create_app(s)) as c:
        ops_login(c, ops_passwords)
        new = c.post("/api/aircraft/demo-02/rotate-code").json()["code"]
        newer = c.post("/api/aircraft/demo-02/rotate-code").json()["code"]
        assert len({devices.demo_code(SECRET, "demo-02"), new, newer}) == 3
    with TestClient(create_app(s)) as c2:
        ops_login(c2, ops_passwords)
        assert pair(same_loop(c2), "demo-02", newer).status_code == 200
        assert pair(same_loop(c2), "demo-02", new).status_code == 401
        assert pair(same_loop(c2), "demo-02", devices.demo_code(SECRET, "demo-02")).status_code == 401
        assert newer in c2.get("/api/aircraft").json()[1]["pairing_url"]


def test_a_units_code_stays_show_once(client: TestClient, ops_passwords: dict[str, str], unit: dict):
    ops_login(client, ops_passwords)
    portal_of(client).call(client.app.state.rt.refresh_registry)  # the CLI wrote the unit from outside
    assert client.get("/api/aircraft/unit-01/qr").status_code == 409
    row = next(a for a in client.get("/api/aircraft").json() if a["id"] == "unit-01")
    assert row["pairing_url"] is None
    new = client.post("/api/aircraft/unit-01/rotate-code").json()
    assert new["code"] != unit["code"] and pair(same_loop(client), "unit-01", unit["code"]).status_code == 401
    assert pair(same_loop(client), "unit-01", new["code"]).status_code == 200


def test_the_demo_code_is_ten_base32_characters_and_stable():
    code = devices.demo_code(SECRET, "demo-01")
    assert re.fullmatch(r"[A-Z2-7]{10}", code) and code == devices.demo_code(SECRET, "demo-01")
    assert code != devices.demo_code(SECRET, "demo-02") and code != devices.demo_code("other", "demo-01")


def test_pilot_logout_unpairs_the_screen(client: TestClient):
    assert pair(client, "demo-01", devices.demo_code(SECRET, "demo-01")).status_code == 200
    assert client.post("/api/pilot/logout").status_code == 200
    assert client.get("/api/pilot/me").status_code == 401


def test_the_pilot_ack_is_per_screen_session(client: TestClient):
    code = devices.demo_code(SECRET, "demo-01")
    pair(client, "demo-01", code)
    assert client.get("/api/pilot/me").json()["disclaimer_ack_version"] is None
    assert client.post("/api/pilot/ack", json={"version": disclaimer.DISCLAIMER_VERSION}).status_code == 204
    assert client.get("/api/pilot/me").json()["disclaimer_ack_version"] == disclaimer.DISCLAIMER_VERSION
    assert client.post("/api/pilot/ack", json={"version": ""}).status_code == 422
    client.post("/api/pilot/logout")
    pair(client, "demo-01", code)
    assert client.get("/api/pilot/me").json()["disclaimer_ack_version"] is None  # a new pairing shows it again


# ---------------------------------------------------------------------------------------------- disclaimer texts
def test_the_disclaimer_texts_and_version_are_pinned(client: TestClient):
    body = client.get("/api/disclaimer").json()
    assert body["version"] == "2026-11-30"
    assert body["banner"] == "Prototype · advisory only · not certified · not for flight · not ATC"
    assert body["pilot"] == (
        "AeroLink is a prototype and is advisory only. It is not certified or approved by the FAA, and it is not an air "
        "traffic control service or a collision-avoidance system. Its AI predicts traffic and suggests routes, and it can "
        "be wrong or out of date. Traffic shown is simulated or reported by AeroLink units only and can be incomplete or "
        "delayed, so an empty screen does not mean the sky is empty. You, as pilot in command, remain responsible for the "
        "safe operation of your aircraft: keep looking outside and follow the clearances and instructions ATC gives you "
        "directly. A route recommendation in AeroLink is not a clearance. AeroLink records your aircraft's position and "
        "routes and shows them to AeroLink Ops staff."
    )
    assert body["ops"] == (
        "AeroLink is a prototype and is advisory only. It is not an FAA system, and nothing here replaces your approved "
        "displays, procedures or authority. Its AI predicts traffic and may be wrong or out of date. Traffic shown is "
        "simulated or reported by AeroLink units only and can be incomplete or delayed. Nothing AeroLink shows is an ATC "
        "clearance or instruction; use your normal channels. AeroLink records your actions under your username."
    )
    assert set(body) == {"version", "banner", "pilot", "ops"}


# ---------------------------------------------------------------------------------------------- device tokens
@pytest.fixture
def unit(client: TestClient, tmp_path: Path):
    """A provisioned unit (``unit-01``) with its pairing code and device token."""
    import asyncio

    from aerolink.service.store import Store

    s: Settings = client.app.state.settings

    async def go():
        st = Store.connect(s.database_url)
        try:
            return await devices.provision(st, "unit-01", "N123AL", "https://aerolink.test", tmp_path / "labels")
        finally:
            await st.close()

    r = asyncio.run(go())
    return r


def post_tel(c: TestClient, token: str | None, body) -> httpx.Response:
    import json

    h = {"Authorization": f"Bearer {token}"} if token else {}
    return c.post("/api/telemetry", content=json.dumps(body), headers=h)


def test_device_token_rules(client: TestClient, unit: dict):
    tok = unit["token"]
    assert post_tel(client, tok, tel("unit-01")).status_code == 202
    assert post_tel(client, tok, [tel("unit-01", at=datetime.now(UTC))]).status_code == 202
    assert post_tel(client, None, tel("unit-01")).status_code == 401  # no token
    assert post_tel(client, "wrong-token", tel("unit-01")).status_code == 401
    r = post_tel(client, tok, tel("demo-01"))  # a token for A posting B
    assert r.status_code == 403 and r.json()["detail"]["error"] == "wrong_aircraft"
    assert (
        post_tel(client, tok, [tel("unit-01"), tel("demo-01")]).status_code == 403
    )  # one wrong record rejects the batch


def test_provision_prints_code_and_token_once_and_writes_the_label(unit: dict, client: TestClient):
    assert re.fullmatch(r"[A-Z2-7]{10}", unit["code"]) and len(unit["token"]) >= 40
    assert unit["url"] == f"https://aerolink.test/device/unit-01?code={unit['code']}"
    assert [p.suffix for p in unit["label_files"]] == [".svg", ".png"] and all(p.exists() for p in unit["label_files"])
    assert pair(client, "unit-01", unit["code"]).status_code == 200  # the unit's code pairs a screen
    assert pair(same_loop(client), "unit-01", "AAAAAAAAAA").status_code == 401


def test_a_batch_is_rejected_whole_and_errors_say_where(client: TestClient, unit: dict):
    bad = tel("unit-01")
    bad["lat"] = 123.0
    r = post_tel(client, unit["token"], [tel("unit-01"), bad])
    assert r.status_code == 422 and r.json()["detail"]["errors"]
    assert client.get("/api/state").status_code == 401  # (state needs a session; nothing was ingested either way)
    extra = dict(tel("unit-01"), vehicle_type="x")  # unknown fields are errors in v5
    assert post_tel(client, unit["token"], extra).status_code == 422
    assert post_tel(client, unit["token"], []).status_code == 422
    assert post_tel(client, unit["token"], [tel("unit-01")] * 101).status_code == 422
    assert (
        client.post(
            "/api/telemetry", content="not json", headers={"Authorization": f"Bearer {unit['token']}"}
        ).status_code
        == 422
    )


def test_the_unit_token_does_not_open_any_other_endpoint(client: TestClient, unit: dict):
    h = {"Authorization": f"Bearer {unit['token']}"}
    for path in ("/api/state", "/api/aircraft", "/api/network", "/api/traffic"):
        assert client.get(path, headers=h).status_code == 401


# ---------------------------------------------------------------------------------------------- access matrix
class Actors:
    """Five callers: no session, ops, a screen paired to demo-01 (A), one paired to demo-02 (B), unit-01's device token."""

    def __init__(self, app, passwords: dict[str, str], unit: dict):
        self.none = TestClient(app)
        self.ops = TestClient(app)
        ops_login(self.ops, passwords)
        self.pilot_a, self.pilot_b = TestClient(app), TestClient(app)
        assert pair(self.pilot_a, "demo-01", devices.demo_code(SECRET, "demo-01")).status_code == 200
        assert pair(self.pilot_b, "demo-02", devices.demo_code(SECRET, "demo-02")).status_code == 200
        self.device = TestClient(app)
        self.device.headers["Authorization"] = f"Bearer {unit['token']}"

    def all(self):
        return {
            "none": self.none,
            "ops": self.ops,
            "pilot_a": self.pilot_a,
            "pilot_b": self.pilot_b,
            "device": self.device,
        }


RID = str(uuid4())
FLIGHT = str(uuid4())


def _open(m, p, **kw):
    return (m, p, kw, {a: {200} for a in ("none", "ops", "pilot_a", "pilot_b", "device")})


def _guard(m, p, allowed: set[str], ok: set[int], **kw):
    exp = {}
    for actor in ("none", "ops", "pilot_a", "pilot_b", "device"):
        if actor in allowed:
            exp[actor] = ok
        elif actor in ("none", "device"):
            exp[actor] = {401}
        else:
            exp[actor] = {403}
    return (m, p, kw, exp)


ROUTE_A = lambda: {"json": route_request("demo-01", "ev-orl")}  # noqa: E731
MATRIX = [
    _open("GET", "/healthz"),
    _open("GET", "/readyz"),
    _open("GET", "/api/disclaimer"),
    _guard("GET", "/api/network", {"ops", "pilot_a", "pilot_b"}, {200}),
    _guard("GET", "/api/state", {"ops", "pilot_a", "pilot_b"}, {200}),
    _guard("GET", "/api/traffic", {"ops", "pilot_a", "pilot_b"}, {200}),
    _guard("GET", "/api/aircraft", {"ops"}, {200}),
    _guard("GET", "/api/aircraft/demo-01/qr", {"ops"}, {200}),
    _guard("GET", "/api/scenarios", {"ops"}, {200}),
    _guard("GET", "/api/eval", {"ops"}, {200, 404}),
    _guard("GET", "/api/predictions/accuracy", {"ops"}, {200}),
    _guard("PUT", "/api/scenario", {"ops"}, {409}, json={"name": "nominal_day"}),  # the simulator is off in tests
    _guard("POST", "/api/auth/ack", {"ops"}, {204}, json={"version": "v"}),
    _guard("POST", "/api/pilot/ack", {"pilot_a", "pilot_b"}, {204}, json={"version": "v"}),
    _guard("GET", "/api/pilot/me", {"pilot_a", "pilot_b"}, {200}),
    _guard("POST", "/api/routes", {"ops", "pilot_a"}, {200}),  # aircraft demo-01: pilot B is not its pilot
    _guard("POST", "/api/flights", {"pilot_a"}, {404}),  # a request that never existed, for demo-01
    _guard("GET", "/api/flights/{flight}", {"ops", "pilot_a"}, {200}),
    _guard("POST", "/api/flights/{flight}/end", {"pilot_a"}, {200}),
    ("POST", "/api/telemetry", {}, {"none": {401}, "ops": {401}, "pilot_a": {401}, "pilot_b": {401}, "device": {202}}),
    _guard("POST", "/api/aircraft/demo-03/rotate-code", {"ops"}, {200}),
]


def _planned_flight(c: TestClient, aircraft_id: str) -> str:
    """A planned flight of ``aircraft_id`` ev-lal to ev-orl, made without the simulator."""
    rt = c.app.state.rt
    option = rt.planner.option_for_path(rt.planner.network.shortest_paths("ev-lal", "ev-orl", k=1)[0], time.time(), [])

    async def go() -> str:
        row = await rt.add_flight(
            aircraft_id=aircraft_id, source="pilot", request_id=str(uuid4()), option=option,
            departure_s=time.time(), status="planned",
        )  # fmt: skip
        return row["flight_id"]

    return portal_of(c).call(go)


def test_the_access_matrix(make_settings: MakeSettings, ops_passwords: dict[str, str], tmp_path: Path):
    import asyncio

    from aerolink.service.store import Store

    s = make_settings()
    with TestClient(create_app(s)) as c:
        st = Store.connect(s.database_url)
        unit = asyncio.run(devices.provision(st, "unit-01", "N123AL", "https://aerolink.test", tmp_path / "labels"))
        asyncio.run(st.close())
        actors = Actors(c.app, ops_passwords, unit)
        flight_id = _planned_flight(c, "demo-01")
        problems = []
        for method, path, kw, expected in MATRIX:
            path = path.replace("{flight}", flight_id)
            for name, who in actors.all().items():
                kwargs = dict(kw)
                if path == "/api/routes":
                    kwargs = ROUTE_A()
                if path == "/api/flights":
                    kwargs = {"json": {**route_request("demo-01", "ev-orl"), "option_id": str(uuid4())}}
                    kwargs["json"].pop("destination_node")
                if path == "/api/telemetry":
                    kwargs = {"content": json.dumps(tel("unit-01"))}
                r = who.request(method, path, **kwargs)
                if r.status_code not in expected[name]:
                    problems.append(f"{method} {path} as {name}: {r.status_code} (want {sorted(expected[name])})")
        # the two ops-only pilot-less endpoints above run last so rotating demo-03 cannot disturb the others
        assert problems == []


def test_every_api_route_is_in_the_matrix_or_explained(client: TestClient):
    """If a route is added without a guard test, this fails."""
    covered = {p.split("?")[0] for _, p, *_ in MATRIX} | {
        "/api/auth/login", "/api/auth/logout", "/api/auth/me", "/api/pair", "/api/pilot/logout",
        "/api/routes", "/api/flights", "/api/flights/{flight_id}", "/api/flights/{flight_id}/end",
        "/api/aircraft/{aircraft_id}/qr", "/api/aircraft/{aircraft_id}/rotate-code",
        "/api/flights/{flight}", "/api/flights/{flight}/end", "/api/aircraft/demo-01/qr", "/api/aircraft/demo-03/rotate-code",
    }  # fmt: skip
    routes = {r.path for r in client.app.routes if getattr(r, "path", "").startswith(("/api", "/healthz", "/readyz"))}
    assert routes - covered == set()


def closed_with(c: TestClient, path: str) -> int:
    """Open a socket that must be closed by the server at once; the close code."""
    from starlette.websockets import WebSocketDisconnect

    with c.websocket_connect(path) as ws, pytest.raises(WebSocketDisconnect) as e:
        ws.receive_json()
    return e.value.code


def test_websockets_need_a_session(client: TestClient, ops_passwords: dict[str, str]):
    for path in ("/ws/live", "/ws/pilot"):
        assert closed_with(client, path) == 4401
    ops_login(client, ops_passwords)
    assert closed_with(client, "/ws/pilot") == 4401  # an Ops cookie is not a pilot
    with client.websocket_connect("/ws/live") as ws:
        assert ws.receive_json()["type"] == "snapshot"


def test_a_pilot_cannot_open_the_ops_socket(client: TestClient):
    pair(client, "demo-01", devices.demo_code(SECRET, "demo-01"))
    assert closed_with(client, "/ws/live") == 4401
    with client.websocket_connect("/ws/pilot") as ws:
        # no track yet (the simulator is off): the socket stays open and sends a heartbeat
        assert ws.receive_json()["type"] == "heartbeat"


_ = (pairing,)
