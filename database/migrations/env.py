import logging
import os
from logging.config import fileConfig

from alembic import context
from dotenv import load_dotenv
from sqlalchemy import create_engine, pool

from database.models import Base

load_dotenv()

config = context.config
# Use alembic.ini logging only for the bare `alembic` CLI. When the app or pytest
# already set up logging, fileConfig would replace their handlers and hide their logs.
if config.config_file_name is not None and not logging.getLogger().handlers:
    fileConfig(config.config_file_name, disable_existing_loggers=False)

logger = logging.getLogger("alembic.env")
target_metadata = Base.metadata
SCHEMA = target_metadata.schema


def database_url() -> str:
    # Migrations run as crm_owner: they need DDL rights that crm_app lacks.
    admin_url = config.attributes.get("url") or os.environ.get("DATABASE_ADMIN_URL")
    if not admin_url:
        raise RuntimeError("Set DATABASE_ADMIN_URL in .env to the crm_owner connection URL")
    return admin_url


def include_name(name, type_, parent_names):
    if type_ == "schema":
        return name == SCHEMA
    return True


def configure(**kwargs) -> None:
    context.configure(
        target_metadata=target_metadata,
        include_schemas=True,
        include_name=include_name,
        version_table_schema=SCHEMA,
        sqlalchemy_module_prefix="sqlalchemy.",
        **kwargs,
    )


def run_migrations_offline() -> None:
    configure(url=database_url(), literal_binds=True, dialect_opts={"paramstyle": "named"})
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    engine = create_engine(database_url(), poolclass=pool.NullPool)
    logger.info(
        "Running migrations as user=%s on database=%s schema=%s",
        engine.url.username,
        engine.url.database,
        SCHEMA,
    )
    with engine.connect() as connection:
        configure(connection=connection)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
