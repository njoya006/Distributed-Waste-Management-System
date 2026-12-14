from functools import lru_cache
from typing import Literal

from pydantic import AliasChoices, Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.roles import ROLES


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = Field(
        default="postgresql+psycopg://dwms:change-me-local-dev-only@localhost:5432/dwms",
        validation_alias=AliasChoices("DATABASE_URL", "ANALYTICS_DATABASE_URL"),
    )
    # Own schema for the read model; never query the locations or requests schemas.
    db_schema: str = Field(
        default="analytics",
        validation_alias=AliasChoices("DB_SCHEMA", "ANALYTICS_DB_SCHEMA"),
    )
    # docs/api/analytics.yaml: /healthz returns 503 past 15 minutes of read-model lag.
    max_read_model_lag_seconds: int = Field(default=900, gt=0)
    # Without a limit, connecting to a missing database can hang instead of failing.
    db_connect_timeout_seconds: int = Field(default=2, gt=0)
    # "memory" keeps the read model in the process: tests and the local lab only.
    read_model_backend: Literal["postgres", "memory"] = "postgres"

    # Token checks: the claims Feature 12 issues (PR #98).
    auth_public_key: str | None = None
    auth_jwks_url: str | None = None
    jwt_issuer: str = "dwms-auth-service"
    jwt_audience: str = "dwms-microservices"
    jwt_leeway_seconds: int = Field(default=30, ge=0)
    # Comma-separated ADR-0001 roles (app/roles.py) that may read analytics (#197).
    analytics_roles: str = "supervisor,admin"

    # Poller (python -m app.poller): reads Feature 18's GET /reports (Discussion #196).
    locations_service_url: str = "http://locations:8001"
    # Until a service login exists (#250), a token with role admin from Feature 12.
    locations_token: str | None = None
    poll_interval_seconds: int = Field(default=30, gt=0)
    poll_overlap_seconds: int = Field(default=10, ge=0)
    poll_page_size: int = Field(default=500, ge=1, le=500)

    @field_validator("database_url")
    @classmethod
    def use_psycopg_driver(cls, url: str) -> str:
        # .env.example writes postgresql+asyncpg://; this service uses psycopg.
        scheme, separator, rest = url.partition("://")
        if separator and scheme.split("+")[0] in ("postgresql", "postgres"):
            return f"postgresql+psycopg://{rest}"
        return url

    @field_validator("analytics_roles")
    @classmethod
    def only_adr_roles(cls, value: str) -> str:
        # A misspelt or retired role name must stop the start-up, not lock everyone out.
        roles = {r.strip() for r in value.split(",") if r.strip()}
        if not roles:
            raise ValueError("ANALYTICS_ROLES names no role")
        if unknown := roles - ROLES:
            raise ValueError(f"ANALYTICS_ROLES has roles outside ADR-0001: {sorted(unknown)}")
        return value

    @property
    def allowed_roles(self) -> frozenset[str]:
        return frozenset(r.strip() for r in self.analytics_roles.split(",") if r.strip())


@lru_cache
def get_settings() -> Settings:
    return Settings()
