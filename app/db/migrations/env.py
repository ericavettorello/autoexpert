import os
from logging.config import fileConfig

from sqlalchemy import engine_from_config
from sqlalchemy import pool
from alembic import context

from app.core.config import settings
from app.db.base import Base


def _is_running_in_docker() -> bool:
    """Best-effort check to avoid host-only URL rewrites inside containers."""
    if os.path.exists("/.dockerenv"):
        return True
    cgroup_path = "/proc/1/cgroup"
    if os.path.exists(cgroup_path):
        try:
            with open(cgroup_path, "r", encoding="utf-8", errors="ignore") as f:
                cgroup = f.read().lower()
            if "docker" in cgroup or "containerd" in cgroup or "kubepods" in cgroup:
                return True
        except OSError:
            pass
    return False


def _resolve_alembic_database_url() -> str:
    """
    Явный URL для миграций (переменная окружения ALEMBIC_DATABASE_URL) имеет приоритет.

    Если в DATABASE_URL указан host.docker.internal, при запуске Alembic **на хосте** (PowerShell/cmd)
    подключение часто идёт с внешнего IP машины — PostgreSQL отклоняет его (no pg_hba.conf entry).
    Тот же сервер на localhost обычно доступен по 127.0.0.1 с разрешённым доступом в pg_hba.

    Отключить подстановку: ALEMBIC_KEEP_DOCKER_HOST=1
    """
    explicit = (os.getenv("ALEMBIC_DATABASE_URL") or "").strip()
    if explicit:
        return explicit
    url = settings.DATABASE_URL
    if os.getenv("ALEMBIC_KEEP_DOCKER_HOST") == "1":
        return url
    # Подмена нужна только для запуска Alembic на хосте (Windows), но не в Docker.
    if "host.docker.internal" in url and not _is_running_in_docker():
        return url.replace("host.docker.internal", "127.0.0.1")
    return url


database_url = _resolve_alembic_database_url()

# импорт моделей нужен для autogenerate!
from app.models.user import User  # noqa: F401
from app.models.case import Case  # noqa: F401
from app.models.document import Document  # noqa: F401
from app.models.pii_mapping import CasePiiMapping  # noqa: F401

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def run_migrations_offline() -> None:
    """Run migrations in 'offline' mode."""
    context.configure(
        url=database_url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    config.set_main_option("sqlalchemy.url", database_url)

    connectable = engine_from_config(
        config.get_section(config.config_ini_section),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )

    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            compare_type=True,
        )

        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
