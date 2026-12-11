from pathlib import Path

import pytest

from alembic import command
from alembic.config import Config

SERVICE = Path(__file__).resolve().parents[1]


def _sql(capsys: pytest.CaptureFixture[str], *steps: str) -> str:
    # Offline mode prints the SQL without a database.
    config = Config(str(SERVICE / "alembic.ini"))
    config.set_main_option("script_location", str(SERVICE / "alembic"))
    for step in steps:
        if step == "upgrade":
            command.upgrade(config, "head", sql=True)
        else:
            command.downgrade(config, "head:base", sql=True)
    return capsys.readouterr().out


def test_upgrade_creates_the_schema_tables_and_spatial_index(
    capsys: pytest.CaptureFixture[str],
) -> None:
    sql = _sql(capsys, "upgrade")
    assert 'CREATE SCHEMA IF NOT EXISTS "analytics"' in sql
    assert "CREATE EXTENSION IF NOT EXISTS postgis" in sql
    assert "CREATE TABLE analytics.report_versions" in sql
    assert "PRIMARY KEY (id, version)" in sql
    assert "CREATE TABLE analytics.poll_state" in sql
    assert "USING gist (location)" in sql
    assert "CREATE TABLE analytics.alembic_version" in sql


def test_downgrade_drops_what_upgrade_made(capsys: pytest.CaptureFixture[str]) -> None:
    sql = _sql(capsys, "downgrade")
    assert "DROP TABLE analytics.poll_state" in sql
    assert "DROP TABLE analytics.report_versions" in sql
