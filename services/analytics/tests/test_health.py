import time
from collections.abc import Iterator
from datetime import datetime, timedelta

import httpx
import pytest
from sqlalchemy.exc import OperationalError

from app.config import get_settings
from app.db import get_engine
from app.health import evaluate
from app.readmodel import PostgresReadModel
from tests.conftest import NOW, Check, FakeProbe

MAX_LAG = 900


@pytest.mark.anyio
async def test_healthy_before_first_poll(client: httpx.AsyncClient) -> None:
    response = await client.get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "data_as_of": None, "lag_seconds": None}


@pytest.mark.anyio
async def test_database_down_is_503(
    client: httpx.AsyncClient, probe: FakeProbe, contract_schema: Check
) -> None:
    probe.up = False
    probe.newest_event = NOW - timedelta(seconds=10)
    response = await client.get("/healthz")
    assert response.status_code == 503
    error = response.json()["error"]
    assert error["code"] == "SERVICE_DEGRADED"
    # Without the database the read-model position is unknown, so it is not reported.
    assert error["details"] == {"status": "degraded", "data_as_of": None, "lag_seconds": None}
    assert error["request_id"] == response.headers["X-Request-Id"]
    contract_schema("ErrorEnvelope", response.json())


@pytest.mark.anyio
async def test_missing_tables_are_503(client: httpx.AsyncClient, probe: FakeProbe) -> None:
    def no_table() -> datetime:
        raise OperationalError("SELECT", {}, Exception("relation does not exist"))

    probe.data_as_of = no_table  # type: ignore[method-assign]
    response = await client.get("/healthz")
    assert response.status_code == 503
    assert response.json()["error"]["details"]["status"] == "degraded"


@pytest.mark.anyio
async def test_reports_read_model_lag(
    client: httpx.AsyncClient, probe: FakeProbe, contract_schema: Check
) -> None:
    probe.newest_event = NOW - timedelta(seconds=4)
    response = await client.get("/healthz")
    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "data_as_of": "2026-12-06T11:59:56Z",
        "lag_seconds": 4,
    }
    contract_schema("Health", response.json())


@pytest.mark.anyio
async def test_read_model_too_far_behind_is_503(
    client: httpx.AsyncClient, probe: FakeProbe
) -> None:
    probe.newest_event = NOW - timedelta(seconds=1692)
    response = await client.get("/healthz")
    assert response.status_code == 503
    error = response.json()["error"]
    assert error["message"] == "The read model is 1692 s behind (limit 900 s)."
    assert error["details"]["lag_seconds"] == 1692


@pytest.mark.parametrize(
    ("lag_seconds", "status"),
    [(0, "ok"), (MAX_LAG, "ok"), (MAX_LAG + 1, "degraded")],
)
def test_lag_limit_is_inclusive(lag_seconds: int, status: str) -> None:
    health = evaluate(True, NOW - timedelta(seconds=lag_seconds), NOW, MAX_LAG)
    assert health.status == status
    assert health.lag_seconds == lag_seconds


def test_event_newer_than_clock_counts_as_no_lag() -> None:
    health = evaluate(True, NOW + timedelta(seconds=5), NOW, MAX_LAG)
    assert health.status == "ok"
    assert health.lag_seconds == 0


@pytest.fixture
def unreachable_database(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    # No connect_timeout in the URL: the service's own default must stop the attempt.
    monkeypatch.setenv("DATABASE_URL", "postgresql://dwms:x@127.0.0.1:1/dwms")
    get_settings.cache_clear()
    get_engine.cache_clear()
    yield
    get_settings.cache_clear()
    get_engine.cache_clear()


@pytest.mark.usefixtures("unreachable_database")
def test_database_probe_fails_fast_on_unreachable_database() -> None:
    started = time.monotonic()
    assert PostgresReadModel(get_engine()).ping() is False
    # Without a connect timeout this hung for minutes on Windows.
    assert time.monotonic() - started < 10
