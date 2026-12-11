"""Create the analytics read model.

Revision ID: 0001
Revises:
"""

import sqlalchemy as sa
from geoalchemy2 import Geometry

from alembic import op
from app.config import get_settings

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

SCHEMA = get_settings().db_schema


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS postgis")
    op.create_table(
        "report_versions",
        sa.Column("id", sa.String(36), nullable=False),
        sa.Column("version", sa.Integer, nullable=False),
        sa.Column("tenant_id", sa.String(100), nullable=False),
        sa.Column("latitude", sa.Float, nullable=False),
        sa.Column("longitude", sa.Float, nullable=False),
        sa.Column("location", Geometry("POINT", srid=4326, spatial_index=False), nullable=False),
        sa.Column("amount_bucket", sa.String(20), nullable=False),
        sa.Column("waste_type", sa.String(20), nullable=False),
        sa.Column("status", sa.String(30), nullable=False),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", "version"),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_report_versions_tenant_updated",
        "report_versions",
        ["tenant_id", "updated_at"],
        schema=SCHEMA,
    )
    op.create_index(
        "ix_report_versions_tenant_observed",
        "report_versions",
        ["tenant_id", "observed_at"],
        schema=SCHEMA,
    )
    # GiST index for the bbox filter (ST_Intersects) of /volume/areas.
    op.create_index(
        "ix_report_versions_location",
        "report_versions",
        ["location"],
        postgresql_using="gist",
        schema=SCHEMA,
    )
    op.create_table(
        "poll_state",
        sa.Column("id", sa.Integer, primary_key=True, autoincrement=False),
        sa.Column("watermark", sa.DateTime(timezone=True), nullable=True),
        sa.Column("data_as_of", sa.DateTime(timezone=True), nullable=True),
        schema=SCHEMA,
    )


def downgrade() -> None:
    op.drop_table("poll_state", schema=SCHEMA)
    op.drop_index("ix_report_versions_location", "report_versions", schema=SCHEMA)
    op.drop_index("ix_report_versions_tenant_observed", "report_versions", schema=SCHEMA)
    op.drop_index("ix_report_versions_tenant_updated", "report_versions", schema=SCHEMA)
    op.drop_table("report_versions", schema=SCHEMA)
