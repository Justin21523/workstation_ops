from __future__ import annotations

from logging.config import fileConfig

from alembic import context
from sqlalchemy import engine_from_config, pool
import sqlalchemy as sa

from h3_studio.core.config import get_settings
from h3_studio.db import models  # noqa: F401
from h3_studio.db.base import Base

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

config.set_main_option("sqlalchemy.url", get_settings().resolved_database_url)
target_metadata = Base.metadata


def run_migrations_offline() -> None:
    context.configure(
        url=config.get_main_option("sqlalchemy.url"),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        render_as_batch=True,
        compare_type=_compare_type,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            render_as_batch=True,
            compare_type=_compare_type,
        )
        with context.begin_transaction():
            context.run_migrations()


def _compare_type(context, inspected_column, metadata_column, inspected_type, metadata_type):
    """Ignore SQLite's VARCHAR representation of non-native SQLAlchemy enums."""
    if context.dialect.name == "sqlite" and isinstance(metadata_type, sa.Enum):
        return False
    return None


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
