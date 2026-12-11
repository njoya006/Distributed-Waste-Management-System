from collections.abc import AsyncIterator, Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
import yaml
from openapi_schema_validator import OAS31Validator
from referencing import Registry
from referencing.jsonschema import DRAFT202012

from app.config import get_settings
from app.health import get_now, get_probe
from app.main import create_app
from app.readmodel import MemoryReadModel, PollState, ReportVersion
from lab.tokens import TokenSigner

NOW = datetime(2026, 12, 6, 12, 0, 0, tzinfo=UTC)
CONTRACT = Path(__file__).resolve().parents[3] / "docs" / "api" / "analytics.yaml"
# contract_schema(name, body): asserts that body matches the contract schema `name`.
Check = Callable[[str, Any], None]


@dataclass
class FakeProbe:
    up: bool = True
    newest_event: datetime | None = None

    def ping(self) -> bool:
        return self.up

    def data_as_of(self) -> datetime | None:
        return self.newest_event


def version(
    report_id: str,
    number: int = 1,
    *,
    tenant: str = "district-douala-01",
    bucket: str = "moderate",
    waste: str = "household",
    status: str = "open",
    observed: datetime = NOW - timedelta(days=2),
    updated: datetime | None = None,
    lat: float = 4.0512,
    lon: float = 9.7064,
) -> ReportVersion:
    return ReportVersion(
        id=report_id,
        version=number,
        tenant_id=tenant,
        latitude=lat,
        longitude=lon,
        amount_bucket=bucket,
        waste_type=waste,
        status=status,
        observed_at=observed,
        updated_at=updated or observed,
    )


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
def probe() -> FakeProbe:
    return FakeProbe()


@pytest.fixture
async def client(probe: FakeProbe) -> AsyncIterator[httpx.AsyncClient]:
    app = create_app(read_model=MemoryReadModel())
    app.dependency_overrides[get_probe] = lambda: probe
    app.dependency_overrides[get_now] = lambda: NOW
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://analytics") as c:
        yield c


@pytest.fixture(scope="session")
def signer() -> TokenSigner:
    return TokenSigner()


@pytest.fixture
def auth_key(monkeypatch: pytest.MonkeyPatch, signer: TokenSigner) -> Iterator[None]:
    monkeypatch.setenv("AUTH_PUBLIC_KEY", signer.public_pem)
    monkeypatch.delenv("AUTH_JWKS_URL", raising=False)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture
def read_model() -> MemoryReadModel:
    model = MemoryReadModel()
    model.save([], PollState(watermark=NOW, data_as_of=NOW))
    return model


@pytest.fixture
async def api(read_model: MemoryReadModel, auth_key: None) -> AsyncIterator[httpx.AsyncClient]:
    transport = httpx.ASGITransport(app=create_app(read_model=read_model))
    async with httpx.AsyncClient(transport=transport, base_url="http://analytics") as c:
        yield c


@pytest.fixture(scope="session")
def contract_schema() -> Any:
    document = yaml.safe_load(CONTRACT.read_text(encoding="utf-8"))
    registry: Registry[Any] = Registry().with_resource(
        "urn:analytics", DRAFT202012.create_resource(document)
    )

    def check(schema_name: str, body: Any) -> None:
        schema = {"$ref": f"urn:analytics#/components/schemas/{schema_name}"}
        errors = [e.message for e in OAS31Validator(schema, registry=registry).iter_errors(body)]
        assert not errors, errors

    return check
