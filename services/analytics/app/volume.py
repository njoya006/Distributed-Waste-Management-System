from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Annotated, Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import JSONResponse

from app import aggregate
from app.aggregate import Interval, RangeTooLarge, TooManyCells
from app.auth import Principal, get_principal
from app.errors import ApiError
from app.readmodel import BBox, ReadModel

MAX_PERIOD = timedelta(days=366)
MAX_POINTS = 400
MAX_CELLS = 5000
MIN_PRECISION, MAX_PRECISION = 4, 7
WASTE_TYPES = frozenset(
    {"household", "plastic", "organic", "construction", "electronic", "hazardous", "mixed", "other"}
)
# The figures depend on the caller's token (district, role), so a shared cache must not
# serve one caller's answer to another.
CACHE_HEADERS = {"Cache-Control": "private, max-age=60", "Vary": "Authorization"}

router = APIRouter(prefix="/api/v1/analytics/volume", tags=["obj3"])


def get_read_model(request: Request) -> ReadModel:
    read_model: ReadModel = request.app.state.read_model
    return read_model


@dataclass(frozen=True)
class Scope:
    tenant_id: str
    start: datetime
    end: datetime
    at: datetime  # end of the period: the earliest of `to`, `as_of` and data_as_of
    data_as_of: datetime
    waste_types: set[str]


def _iso(value: datetime) -> str:
    return value.isoformat().replace("+00:00", "Z")


def _bad(code: str, message: str, details: dict[str, Any] | None = None) -> ApiError:
    return ApiError(400, code, message, details)


def _require_offset(name: str, value: datetime) -> None:
    if value.tzinfo is None:
        raise _bad("VALIDATION_ERROR", f"{name} must include a time zone offset (RFC 3339).")


def _waste_types(raw: list[str] | None) -> set[str]:
    chosen = {part.strip() for item in raw or [] for part in item.split(",") if part.strip()}
    unknown = chosen - WASTE_TYPES
    if unknown:
        raise _bad("VALIDATION_ERROR", f"waste_type: unknown value(s) {sorted(unknown)}.")
    return chosen


def build_scope(
    principal: Principal,
    read_model: ReadModel,
    start: datetime,
    end: datetime,
    tenant_id: str | None,
    as_of: datetime | None,
    waste_type: list[str] | None,
) -> Scope:
    _require_offset("from", start)
    _require_offset("to", end)
    if end <= start:
        raise _bad("VALIDATION_ERROR", "`to` must be after `from`.")
    if end - start > MAX_PERIOD:
        raise _bad("RANGE_TOO_LARGE", "The period must not exceed 366 days or 400 intervals.")
    tenant = tenant_id or principal.tenant_id
    if tenant != principal.tenant_id and principal.role != "admin":
        raise ApiError(403, "FORBIDDEN", "Only an admin may read another district.")
    complete = read_model.data_as_of()
    if complete is None:
        raise ApiError(
            503, "READ_MODEL_NOT_READY", "Analytics has not finished its first poll yet."
        )
    # Never past data_as_of: then `as_of=<returned data_as_of>` replays this answer.
    at, snapshot = min(end, complete), complete
    if as_of is not None:
        _require_offset("as_of", as_of)
        if as_of > complete:
            raise _bad(
                "AS_OF_NOT_AVAILABLE",
                f"as_of must not be later than data_as_of ({_iso(complete)}).",
                {"data_as_of": _iso(complete)},
            )
        at, snapshot = min(end, as_of), as_of
    return Scope(tenant, start, end, at, snapshot, _waste_types(waste_type))


def _period(scope: Scope) -> dict[str, Any]:
    return {
        "tenant_id": scope.tenant_id,
        "from": _iso(scope.start),
        "to": _iso(scope.end),
        "data_as_of": _iso(scope.data_as_of),
    }


def _parse_bbox(raw: str) -> BBox:
    try:
        min_lon, min_lat, max_lon, max_lat = (float(part) for part in raw.split(","))
    except ValueError:
        raise _bad("VALIDATION_ERROR", "bbox must be minLon,minLat,maxLon,maxLat.") from None
    box = BBox(min_lon, min_lat, max_lon, max_lat)
    inside_world = -180 <= min_lon <= max_lon <= 180 and -90 <= min_lat <= max_lat <= 90
    if not inside_world:
        raise _bad("VALIDATION_ERROR", "bbox must be inside WGS 84 bounds with min <= max.")
    return box


From = Annotated[datetime, Query(alias="from")]
To = Annotated[datetime, Query()]
WasteTypeParam = Annotated[list[str] | None, Query()]
CurrentUser = Annotated[Principal, Depends(get_principal)]
Model = Annotated[ReadModel, Depends(get_read_model)]


@router.get("/summary")
def volume_summary(
    principal: CurrentUser,
    read_model: Model,
    start: From,
    to: To,
    waste_type: WasteTypeParam = None,
    tenant_id: str | None = None,
    as_of: datetime | None = None,
) -> JSONResponse:
    scope = build_scope(principal, read_model, start, to, tenant_id, as_of, waste_type)
    states = read_model.states_at(scope.tenant_id, scope.at)
    firsts = read_model.first_versions(scope.tenant_id, scope.start, scope.end, scope.at)
    body = aggregate.summary(
        aggregate.live_states(states, scope.waste_types),
        aggregate.counted_reports(firsts, states, scope.waste_types),
        scope.at,
    )
    return JSONResponse({**_period(scope), **body}, headers=CACHE_HEADERS)


@router.get("/timeseries")
def volume_timeseries(
    principal: CurrentUser,
    read_model: Model,
    start: From,
    to: To,
    interval: Interval = "day",
    tz: str = "Africa/Douala",
    waste_type: WasteTypeParam = None,
    tenant_id: str | None = None,
    as_of: datetime | None = None,
) -> JSONResponse:
    scope = build_scope(principal, read_model, start, to, tenant_id, as_of, waste_type)
    try:
        zone = ZoneInfo(tz)
    except (ZoneInfoNotFoundError, ValueError):
        raise _bad("VALIDATION_ERROR", f"tz: unknown time zone {tz!r}.") from None
    try:
        starts = aggregate.interval_starts(scope.start, scope.end, interval, zone, MAX_POINTS)
    except RangeTooLarge:
        raise _bad(
            "RANGE_TOO_LARGE", "The period must not exceed 366 days or 400 intervals."
        ) from None
    states = read_model.states_at(scope.tenant_id, scope.at)
    firsts = read_model.first_versions(scope.tenant_id, scope.start, scope.end, scope.at)
    reports = aggregate.counted_reports(firsts, states, scope.waste_types)
    body = {
        **_period(scope),
        "interval": interval,
        "tz": tz,
        "points": aggregate.timeseries(reports, starts, interval),
    }
    return JSONResponse(body, headers=CACHE_HEADERS)


@router.get("/areas")
def volume_areas(
    principal: CurrentUser,
    read_model: Model,
    start: From,
    to: To,
    bbox: str | None = None,
    precision: Annotated[int, Query(ge=MIN_PRECISION, le=MAX_PRECISION)] = 6,
    waste_type: WasteTypeParam = None,
    tenant_id: str | None = None,
    as_of: datetime | None = None,
) -> JSONResponse:
    scope = build_scope(principal, read_model, start, to, tenant_id, as_of, waste_type)
    box = _parse_bbox(bbox) if bbox is not None else None
    states = aggregate.live_states(
        read_model.states_at(scope.tenant_id, scope.at, box), scope.waste_types
    )
    try:
        features = aggregate.areas(states, scope.at, precision, MAX_CELLS, MIN_PRECISION)
    except TooManyCells as exc:
        raise _bad(
            "TOO_MANY_CELLS",
            f"The box holds {exc.cell_count} cells at precision {precision}; "
            f"at most {exc.max_cells} are returned.",
            {
                "cell_count": exc.cell_count,
                "max_cells": exc.max_cells,
                "suggested_precision": exc.suggested_precision,
            },
        ) from None
    body = {
        "type": "FeatureCollection",
        "tenant_id": scope.tenant_id,
        "data_as_of": _iso(scope.data_as_of),
        "features": features,
    }
    return JSONResponse(body, headers=CACHE_HEADERS, media_type="application/geo+json")
