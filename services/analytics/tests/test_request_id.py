import re
import time
from collections.abc import AsyncIterator

import httpx
import pytest

from app import requestid
from app.main import create_app
from app.readmodel import MemoryReadModel
from tests.conftest import Check

SUMMARY = "/api/v1/analytics/volume/summary"
PERIOD = {"from": "2026-11-01T00:00:00Z", "to": "2026-12-01T00:00:00Z"}
ULID = re.compile(r"[0-9A-HJKMNP-TV-Z]{26}")
GATEWAY_ID = "01HVXL7Q3M2K9T5R8B1C4D6E0F"


@pytest.mark.anyio
async def test_gateway_request_id_is_echoed(client: httpx.AsyncClient) -> None:
    response = await client.get("/healthz", headers={"X-Request-Id": GATEWAY_ID})
    assert response.headers["X-Request-Id"] == GATEWAY_ID


@pytest.mark.anyio
async def test_error_body_carries_the_request_id(
    api: httpx.AsyncClient, contract_schema: Check
) -> None:
    response = await api.get(SUMMARY, params=PERIOD, headers={"X-Request-Id": GATEWAY_ID})
    assert response.status_code == 401
    assert response.json()["error"]["request_id"] == GATEWAY_ID
    assert response.headers["X-Request-Id"] == GATEWAY_ID
    # An error must never be cached.
    assert response.headers["Cache-Control"] == "no-store"
    contract_schema("ErrorEnvelope", response.json())


@pytest.mark.anyio
async def test_missing_request_id_gets_a_new_ulid(api: httpx.AsyncClient) -> None:
    response = await api.get(SUMMARY, params=PERIOD)
    request_id = response.headers["X-Request-Id"]
    assert ULID.fullmatch(request_id)
    assert response.json()["error"]["request_id"] == request_id


@pytest.mark.anyio
@pytest.mark.parametrize("sent", ["has space", "x" * 65, "a;b", ""])
async def test_unsafe_request_id_is_replaced(client: httpx.AsyncClient, sent: str) -> None:
    response = await client.get("/healthz", headers={"X-Request-Id": sent})
    assert ULID.fullmatch(response.headers["X-Request-Id"])


def test_ulids_sort_by_creation_time(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = iter([1_796_000_000_000_000_000, 1_796_000_000_001_000_000])  # 1 ms apart
    monkeypatch.setattr(time, "time_ns", lambda: next(clock))
    first, second = requestid.new_ulid(), requestid.new_ulid()
    assert ULID.fullmatch(first) and ULID.fullmatch(second)
    assert first < second


@pytest.fixture
async def failing_api() -> AsyncIterator[httpx.AsyncClient]:
    app = create_app(read_model=MemoryReadModel())

    @app.get("/boom")
    def boom() -> None:
        raise RuntimeError("secret internals")

    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://analytics") as c:
        yield c


@pytest.mark.anyio
async def test_unexpected_error_keeps_the_request_id(
    failing_api: httpx.AsyncClient, contract_schema: Check, caplog: pytest.LogCaptureFixture
) -> None:
    response = await failing_api.get("/boom", headers={"X-Request-Id": GATEWAY_ID})
    assert response.status_code == 500
    body = response.json()
    assert body["error"]["request_id"] == GATEWAY_ID
    assert response.headers["X-Request-Id"] == GATEWAY_ID
    assert "secret internals" not in response.text
    # The log line holds the same id, so support can find the stack trace.
    assert GATEWAY_ID in caplog.text
    contract_schema("ErrorEnvelope", body)
