from functools import lru_cache

from pydantic import AliasChoices, Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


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

    @field_validator("database_url")
    @classmethod
    def use_psycopg_driver(cls, url: str) -> str:
        # .env.example writes postgresql+asyncpg://; this service uses psycopg.
        scheme, separator, rest = url.partition("://")
        if separator and scheme.split("+")[0] in ("postgresql", "postgres"):
            return f"postgresql+psycopg://{rest}"
        return url


@lru_cache
def get_settings() -> Settings:
    return Settings()
