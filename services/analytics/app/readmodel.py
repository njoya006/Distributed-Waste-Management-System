import threading
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from datetime import datetime
from typing import Any, Protocol

from geoalchemy2 import functions as gf
from sqlalchemy import Engine, Select, func, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import SQLAlchemyError

from app.tables import poll_state, report_versions


@dataclass(frozen=True)
class ReportVersion:
    id: str
    version: int
    tenant_id: str
    latitude: float
    longitude: float
    amount_bucket: str
    waste_type: str
    status: str
    observed_at: datetime
    updated_at: datetime


@dataclass(frozen=True)
class BBox:
    min_lon: float
    min_lat: float
    max_lon: float
    max_lat: float

    def contains(self, longitude: float, latitude: float) -> bool:
        return (
            self.min_lon <= longitude <= self.max_lon and self.min_lat <= latitude <= self.max_lat
        )


@dataclass(frozen=True)
class PollState:
    watermark: datetime | None
    data_as_of: datetime | None


class ReadModel(Protocol):
    def ping(self) -> bool: ...

    def data_as_of(self) -> datetime | None: ...

    def poll_state(self) -> PollState: ...

    def save(self, versions: Sequence[ReportVersion], state: PollState) -> None: ...

    # Newest version of each record with updated_at <= at (its state at that instant).
    def states_at(
        self, tenant_id: str, at: datetime, bbox: BBox | None = None
    ) -> list[ReportVersion]: ...

    # Oldest known version of each record observed in [start, end), seen by `at`.
    def first_versions(
        self, tenant_id: str, start: datetime, end: datetime, at: datetime
    ) -> list[ReportVersion]: ...


class MemoryReadModel:
    def __init__(self) -> None:
        self._versions: dict[tuple[str, int], ReportVersion] = {}
        self._state = PollState(watermark=None, data_as_of=None)
        self._lock = threading.Lock()

    def ping(self) -> bool:
        return True

    def data_as_of(self) -> datetime | None:
        return self._state.data_as_of

    def poll_state(self) -> PollState:
        return self._state

    def save(self, versions: Sequence[ReportVersion], state: PollState) -> None:
        with self._lock:
            for v in versions:
                self._versions.setdefault((v.id, v.version), v)
            self._state = state

    def _pick(self, rows: list[ReportVersion], newest: bool) -> list[ReportVersion]:
        chosen: dict[str, ReportVersion] = {}
        for v in rows:
            current = chosen.get(v.id)
            if current is None or (v.version > current.version) == newest:
                chosen[v.id] = v
        return list(chosen.values())

    def states_at(
        self, tenant_id: str, at: datetime, bbox: BBox | None = None
    ) -> list[ReportVersion]:
        with self._lock:
            rows = [
                v
                for v in self._versions.values()
                if v.tenant_id == tenant_id
                and v.updated_at <= at
                and (bbox is None or bbox.contains(v.longitude, v.latitude))
            ]
        return self._pick(rows, newest=True)

    def first_versions(
        self, tenant_id: str, start: datetime, end: datetime, at: datetime
    ) -> list[ReportVersion]:
        with self._lock:
            rows = [
                v
                for v in self._versions.values()
                if v.tenant_id == tenant_id and start <= v.observed_at < end and v.updated_at <= at
            ]
        return self._pick(rows, newest=False)


_COLUMNS = (
    report_versions.c.id,
    report_versions.c.version,
    report_versions.c.tenant_id,
    report_versions.c.latitude,
    report_versions.c.longitude,
    report_versions.c.amount_bucket,
    report_versions.c.waste_type,
    report_versions.c.status,
    report_versions.c.observed_at,
    report_versions.c.updated_at,
)


def states_query(tenant_id: str, at: datetime, bbox: BBox | None) -> Select[Any]:
    query = (
        select(*_COLUMNS)
        .where(report_versions.c.tenant_id == tenant_id, report_versions.c.updated_at <= at)
        .distinct(report_versions.c.id)
        .order_by(report_versions.c.id, report_versions.c.version.desc())
    )
    if bbox is not None:
        # A record's position never changes (Feature 18), so filtering versions is safe.
        envelope = gf.ST_MakeEnvelope(bbox.min_lon, bbox.min_lat, bbox.max_lon, bbox.max_lat, 4326)
        query = query.where(gf.ST_Intersects(report_versions.c.location, envelope))
    return query


def first_versions_query(
    tenant_id: str, start: datetime, end: datetime, at: datetime
) -> Select[Any]:
    return (
        select(*_COLUMNS)
        .where(
            report_versions.c.tenant_id == tenant_id,
            report_versions.c.observed_at >= start,
            report_versions.c.observed_at < end,
            report_versions.c.updated_at <= at,
        )
        .distinct(report_versions.c.id)
        .order_by(report_versions.c.id, report_versions.c.version.asc())
    )


class PostgresReadModel:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def ping(self) -> bool:
        try:
            with self._engine.connect() as connection:
                connection.execute(text("SELECT 1"))
        except SQLAlchemyError:
            return False
        return True

    def data_as_of(self) -> datetime | None:
        return self.poll_state().data_as_of

    def poll_state(self) -> PollState:
        with self._engine.connect() as connection:
            row = connection.execute(
                select(poll_state.c.watermark, poll_state.c.data_as_of).where(poll_state.c.id == 1)
            ).first()
        return PollState(row.watermark, row.data_as_of) if row else PollState(None, None)

    def save(self, versions: Sequence[ReportVersion], state: PollState) -> None:
        # One transaction: the versions and the new poll state are stored together or not at all.
        with self._engine.begin() as connection:
            if versions:
                for v in versions:
                    point = func.ST_SetSRID(func.ST_MakePoint(v.longitude, v.latitude), 4326)
                    connection.execute(
                        insert(report_versions)
                        .values(**asdict(v), location=point)
                        .on_conflict_do_nothing()
                    )
            values = {"watermark": state.watermark, "data_as_of": state.data_as_of}
            connection.execute(
                insert(poll_state)
                .values(id=1, **values)
                .on_conflict_do_update(index_elements=[poll_state.c.id], set_=values)
            )

    def _rows(self, query: Select[Any]) -> list[ReportVersion]:
        with self._engine.connect() as connection:
            return [ReportVersion(**row._mapping) for row in connection.execute(query)]

    def states_at(
        self, tenant_id: str, at: datetime, bbox: BBox | None = None
    ) -> list[ReportVersion]:
        return self._rows(states_query(tenant_id, at, bbox))

    def first_versions(
        self, tenant_id: str, start: datetime, end: datetime, at: datetime
    ) -> list[ReportVersion]:
        return self._rows(first_versions_query(tenant_id, start, end, at))
