from datetime import UTC, datetime
from typing import Annotated, Literal, Protocol

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy.exc import SQLAlchemyError

from app.config import Settings, get_settings


class Health(BaseModel):
    # Schema "Health" in docs/api/analytics.yaml.
    status: Literal["ok", "degraded"]
    data_as_of: datetime | None
    lag_seconds: int | None = Field(ge=0)


class HealthProbe(Protocol):
    def ping(self) -> bool: ...

    def data_as_of(self) -> datetime | None: ...


def get_probe(request: Request) -> HealthProbe:
    probe: HealthProbe = request.app.state.read_model
    return probe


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
    database_up = probe.ping()
    data_as_of = None
    if database_up:
        try:
            # Until the first poll completes, data_as_of is null and there is no lag to judge.
            data_as_of = probe.data_as_of()
        except SQLAlchemyError:  # e.g. the poller has not applied the migrations yet
            database_up = False
    health = evaluate(database_up, data_as_of, now, settings.max_read_model_lag_seconds)
    return JSONResponse(
        health.model_dump(mode="json"),
        status_code=200 if health.status == "ok" else 503,
    )
