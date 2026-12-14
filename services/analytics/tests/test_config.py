import pytest

from app.config import Settings


def test_defaults_use_own_schema_and_15_minute_lag(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("DATABASE_URL", "ANALYTICS_DATABASE_URL", "DB_SCHEMA", "ANALYTICS_DB_SCHEMA"):
        monkeypatch.delenv(name, raising=False)
    settings = Settings(_env_file=None)
    assert settings.db_schema == "analytics"
    assert settings.max_read_model_lag_seconds == 900
    assert settings.db_connect_timeout_seconds == 2


def test_asyncpg_url_from_env_example_uses_psycopg(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv(
        "ANALYTICS_DATABASE_URL", "postgresql+asyncpg://dwms:secret@localhost:5432/dwms"
    )
    settings = Settings(_env_file=None)
    assert settings.database_url == "postgresql+psycopg://dwms:secret@localhost:5432/dwms"


def test_compose_database_url_takes_priority(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql://a:b@postgis:5432/dwms")
    monkeypatch.setenv("ANALYTICS_DATABASE_URL", "postgresql://c:d@localhost:5432/other")
    settings = Settings(_env_file=None)
    assert settings.database_url == "postgresql+psycopg://a:b@postgis:5432/dwms"


def test_default_roles_are_supervisor_and_admin(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ANALYTICS_ROLES", raising=False)
    assert Settings(_env_file=None).allowed_roles == {"supervisor", "admin"}


@pytest.mark.parametrize("value", ["operator,admin", "supervisor,reporter", " , "])
def test_roles_setting_accepts_only_adr_roles(monkeypatch: pytest.MonkeyPatch, value: str) -> None:
    # #197: the setting cannot add a role that ADR-0001 does not define.
    monkeypatch.setenv("ANALYTICS_ROLES", value)
    with pytest.raises(ValueError, match="ANALYTICS_ROLES"):
        Settings(_env_file=None)


def test_lag_limit_must_be_positive(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MAX_READ_MODEL_LAG_SECONDS", "0")
    with pytest.raises(ValueError):
        Settings(_env_file=None)
