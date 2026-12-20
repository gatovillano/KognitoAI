from logging.config import fileConfig

from sqlalchemy import engine_from_config
from sqlalchemy import pool

from alembic import context

import sys
import os
sys.path.insert(0, os.path.realpath(os.path.join(os.path.dirname(__file__), '..')))

from core.database import Base
from core.config import settings

# Registrar modelos de extensiones first-party en Base.metadata para Alembic
try:
    from extensions.registry import load_all_extension_models

    load_all_extension_models()
except Exception:
    pass

# this is the Alembic Config object, which provides
# access to the values within the .ini file in use.
config = context.config

# Use synchronous driver for Alembic (not asyncpg).
# DATABASE_URL puede venir como postgresql+asyncpg:// (app) o postgresql://;
# Alembic sync necesita psycopg. Fail-closed sin credenciales por defecto.
_db_url = os.environ.get("DATABASE_URL", "").strip().strip('"').strip("'")
if not _db_url:
    raise RuntimeError(
        "DATABASE_URL no definida: Alembic requiere la URL de conexión por entorno (sin credenciales por defecto)."
    )
for _prefix in ("postgresql+asyncpg://", "postgresql+psycopg2://", "postgres://", "postgresql://"):
    if _db_url.startswith(_prefix):
        _db_url = "postgresql+psycopg://" + _db_url[len(_prefix):]
        break
config.set_main_option("sqlalchemy.url", _db_url.replace("%", "%%"))

# Interpret the config file for Python logging.
# This line sets up loggers basically.
# if config.config_file_name is not None:
#     fileConfig(config.config_file_name)

# add your model's MetaData object here
# for 'autogenerate' support
# from myapp import mymodel
# target_metadata = mymodel.Base.metadata
target_metadata = Base.metadata

# other values from the config, defined by the needs of env.py,
# can be acquired:
# my_important_option = config.get_main_option("my_important_option")
# ... etc.


def include_object(object, name, type_, reflected, compare_to):
    """
    Controla qué objetos se incluyen en la generación de migraciones.
    Ignoramos tablas que son gestionadas externamente (como por LangChain o OnlyOffice).
    """
    if type_ == "table":
        # Lista de tablas que Alembic NUNCA debe intentar borrar aunque no estén en el código
        ignored_tables = [
            "langchain_chat_history",
            "doc_changes",
            "task_result"
        ]
        if name in ignored_tables:
            return False
    return True


def run_migrations_offline() -> None:
    """Run migrations in 'offline' mode.

    This configures the context with just a URL
    and not an Engine, though an Engine is acceptable
    here as well.  By skipping the Engine creation
    we don't even need a DBAPI to be available.

    Calls to context.execute() here emit the given string to the
    script output.

    """
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        include_object=include_object  # Proteger tablas externas
    )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Run migrations in 'online' mode.

    In this scenario we need to create an Engine
    and associate a connection with the context.

    """
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )

    with connectable.connect() as connection:
        context.configure(
            connection=connection, 
            target_metadata=target_metadata,
            include_object=include_object  # Proteger tablas externas
        )

        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
