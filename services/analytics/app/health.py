from datetime import UTC, datetime
from typing import Annotated, Literal, Protocol

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.config import Settings, get_settings
from app.db import get_engine


class Health(BaseModel):
    # Schema "Health" in docs/api/analytics.yaml.
    status: Literal["ok", "degraded"]
    data_as_of: datetime | None
    lag_seconds: int | None = Field(ge=0)


class HealthProbe(Protocol):
    def database_up(self) -> bool: ...

    def data_as_of(self) -> datetime | None: ...


class DatabaseProbe:
    def database_up(self) -> bool:
        try:
            with get_engine().connect() as connection:
                connection.execute(text("SELECT 1"))
        except SQLAlchemyError:
            return False
        return True

    def data_as_of(self) -> datetime | None:
        # The read model does not exist yet: it will be fed by location events
        # once Feature 21 (PostGIS schema) is merged. Until then there is no lag.
        return None


def get_probe() -> HealthProbe:
    return DatabaseProbe()


def get_now() -> datetime:
    return datetime.now(UTC)


def evaluate(
    database_up: bool, data_as_of: datetime | None, now: datetime, max_lag_seconds: int
) -> Health:
    lag = None if data_as_of is None else max(0, int((now - data_as_of).total_seconds()))
    healthy = database_up and (lag is None or lag <= max_lag_seconds)
    return Health(
        status="ok" if healthy else "degraded",
        data_as_of=data_as_of,
        lag_seconds=lag,
    )


router = APIRouter(tags=["Health"])


@router.get("/healthz", response_model=Health, responses={503: {"model": Health}})
def healthz(
    probe: Annotated[HealthProbe, Depends(get_probe)],
    settings: Annotated[Settings, Depends(get_settings)],
    now: Annotated[datetime, Depends(get_now)],
) -> JSONResponse:
    database_up = probe.database_up()
    data_as_of = probe.data_as_of() if database_up else None
    health = evaluate(database_up, data_as_of, now, settings.max_read_model_lag_seconds)
    return JSONResponse(
        health.model_dump(mode="json"),
        status_code=200 if health.status == "ok" else 503,
    )
