"""The database: one Alembic baseline that matches the models, SQLite settings, settings parsing, the provision CLI."""

from __future__ import annotations

import asyncio
from pathlib import Path

import sqlalchemy as sa
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext

from aerolink.service import devices
from aerolink.service.app import migrate
from aerolink.service.db import metadata
from aerolink.service.settings import Settings
from aerolink.service.store import Store

EXPECTED = {"aircraft", "screen_sessions", "route_requests", "planned_flights", "telemetry"}


def test_alembic_upgrade_head_creates_exactly_the_models_tables(tmp_path: Path):
    url = f"sqlite+aiosqlite:///{tmp_path}/data/fresh.db"  # the folder does not exist yet
    migrate(Settings(database_url=url))
    engine = sa.create_engine(f"sqlite:///{tmp_path}/data/fresh.db")
    with engine.connect() as conn:
        tables = set(sa.inspect(conn).get_table_names()) - {"alembic_version"}
        assert tables == EXPECTED == set(metadata.tables)
        diff = compare_metadata(MigrationContext.configure(conn), metadata)  # model and migration agree
        assert diff == [], diff
        assert conn.execute(sa.text("select version_num from alembic_version")).scalar() == "0001"
    engine.dispose()


def test_there_is_one_migration():
    versions = Path(__file__).resolve().parents[1] / "migrations" / "versions"
    assert [p.name for p in versions.glob("*.py")] == ["0001_baseline.py"]


def test_the_store_uses_wal_and_a_busy_timeout(tmp_path: Path):
    async def go():
        st = Store.connect(f"sqlite+aiosqlite:///{tmp_path}/w.db")
        await st.create_all()
        async with st.engine.connect() as c:
            mode = (await c.execute(sa.text("PRAGMA journal_mode"))).scalar()
            busy = (await c.execute(sa.text("PRAGMA busy_timeout"))).scalar()
        await st.close()
        return mode, busy

    assert asyncio.run(go()) == ("wal", 5000)


def test_settings_from_env():
    s = Settings.from_env(
        {
            "DATABASE_URL": "sqlite+aiosqlite:////x/y.db", "SIM_SPEED": "20", "SIM_ENABLED": "0", "SIM_SEED": "7",
            "AEROLINK_COOKIE_SECURE": "0", "TELEMETRY_RETENTION_DAYS": "3", "DEV_CORS": "http://localhost:5173",
            "MODEL_DIR": "/m", "OPS_ADMIN_PASSWORD_HASH": "h",
        }
    )  # fmt: skip
    assert (s.sim_speed, s.sim_enabled, s.sim_seed, s.cookie_secure) == (20.0, False, 7, False)
    assert s.telemetry_retention_days == 3 and s.dev_cors == "http://localhost:5173" and s.model_dir == Path("/m")
    d = Settings.from_env({})
    assert (
        d.sim_enabled
        and d.cookie_secure
        and d.dev_cors == ""
        and d.database_url == "sqlite+aiosqlite:///data/aerolink.db"
    )


def test_provision_cli_rotate_and_token(tmp_path: Path, monkeypatch, capsys):
    db = f"sqlite+aiosqlite:///{tmp_path}/cli.db"
    monkeypatch.setenv("DATABASE_URL", db)
    monkeypatch.setenv("AEROLINK_SITE", "https://aerolink.test")
    out = tmp_path / "labels"
    asyncio.run(Store.connect(db).create_all())
    devices.main(["provision", "unit-01", "--callsign", "n123al", "--out-dir", str(out)])
    text = capsys.readouterr().out
    assert (
        "pairing code (shown once)" in text and "device token (shown once)" in text and (out / "unit-01.svg").exists()
    )
    first_token = text.split("device token (shown once): ")[1].split()[0]
    devices.main(["rotate", "unit-01", "--out-dir", str(out)])
    assert "every paired screen was signed out" in capsys.readouterr().out
    devices.main(["rotate-token", "unit-01"])
    new_token = capsys.readouterr().out.split("(shown once): ")[1].split()[0]
    assert new_token != first_token

    async def who(tok: str):
        st = Store.connect(db)
        try:
            return await st.aircraft_for_token(devices.token_digest(tok))
        finally:
            await st.close()

    assert asyncio.run(who(new_token)) == "unit-01" and asyncio.run(who(first_token)) is None
    devices.main(["list"])
    listing = capsys.readouterr().out
    assert "unit-01" in listing and "N123AL" in listing
