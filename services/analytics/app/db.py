from functools import lru_cache

from sqlalchemy import Engine, create_engine

from app.config import get_settings


@lru_cache
def get_engine() -> Engine:
    # Created on first use, so importing the app never opens a connection.
    return create_engine(get_settings().database_url, pool_pre_ping=True)
