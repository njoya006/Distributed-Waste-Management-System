from logging.config import fileConfig

from sqlalchemy import create_engine, text

from alembic import context
from app.config import get_settings
from app.tables import metadata

if context.config.config_file_name is not None:
    # Keep the loggers of modules imported before this (app.*) working.
    fileConfig(context.config.config_file_name, disable_existing_loggers=False)

settings = get_settings()
schema = settings.db_schema
# The version table lives in the service's own schema, which must exist first.
create_schema = f'CREATE SCHEMA IF NOT EXISTS "{schema}"'


def run_offline() -> None:
    context.configure(
        url=settings.database_url,
        target_metadata=metadata,
        literal_binds=True,
        version_table_schema=schema,
        include_schemas=True,
    )
    with context.begin_transaction():
        context.execute(create_schema)
        context.run_migrations()


def run_online() -> None:
    engine = create_engine(settings.database_url)
    with engine.connect() as connection:
        connection.execute(text(create_schema))
        connection.commit()
        context.configure(
            connection=connection,
            target_metadata=metadata,
            version_table_schema=schema,
            include_schemas=True,
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_offline()
else:
    run_online()
