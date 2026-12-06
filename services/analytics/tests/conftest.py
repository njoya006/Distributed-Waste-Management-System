from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime

import httpx
import pytest

from app.health import get_now, get_probe
from app.main import create_app

NOW = datetime(2026, 12, 6, 12, 0, 0, tzinfo=UTC)


@dataclass
class FakeProbe:
    up: bool = True
    newest_event: datetime | None = None

    def database_up(self) -> bool:
        return self.up

    def data_as_of(self) -> datetime | None:
        return self.newest_event


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
def probe() -> FakeProbe:
    return FakeProbe()


@pytest.fixture
async def client(probe: FakeProbe) -> AsyncIterator[httpx.AsyncClient]:
    app = create_app()
    app.dependency_overrides[get_probe] = lambda: probe
    app.dependency_overrides[get_now] = lambda: NOW
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://analytics") as c:
        yield c
