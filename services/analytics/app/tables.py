from geoalchemy2 import Geometry
from sqlalchemy import (
    Column,
    DateTime,
    Float,
    Index,
    Integer,
    MetaData,
    PrimaryKeyConstraint,
    String,
    Table,
)

from app.config import get_settings

metadata = MetaData(schema=get_settings().db_schema)

# One row per (report id, version) seen by the poller: the read model keeps history,
# so a state "as of" any instant can be rebuilt (contract: as_of, end of the period).
report_versions = Table(
    "report_versions",
    metadata,
    Column("id", String(36), nullable=False),
    Column("version", Integer, nullable=False),
    Column("tenant_id", String(100), nullable=False),
    Column("latitude", Float, nullable=False),
    Column("longitude", Float, nullable=False),
    Column("location", Geometry("POINT", srid=4326, spatial_index=False), nullable=False),
    Column("amount_bucket", String(20), nullable=False),
    Column("waste_type", String(20), nullable=False),
    Column("status", String(30), nullable=False),
    Column("observed_at", DateTime(timezone=True), nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False),
    PrimaryKeyConstraint("id", "version"),
    Index("ix_report_versions_tenant_updated", "tenant_id", "updated_at"),
    Index("ix_report_versions_tenant_observed", "tenant_id", "observed_at"),
    Index("ix_report_versions_location", "location", postgresql_using="gist"),
)

# Single row (id = 1): where the next poll starts and how complete the read model is.
poll_state = Table(
    "poll_state",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=False),
    Column("watermark", DateTime(timezone=True), nullable=True),
    Column("data_as_of", DateTime(timezone=True), nullable=True),
)
