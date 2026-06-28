"""
MedServicePrice.kz — Alembic environment configuration
========================================================
Файл: migrations/env.py

Поддерживает два режима:
  1. Offline (--sql): генерирует SQL-скрипт без подключения к БД.
  2. Online (по умолчанию): применяет миграцию через asyncpg-соединение.

Autogenerate настроен для обнаружения:
  - Новых / удалённых таблиц
  - Изменений типов колонок
  - Новых / удалённых индексов и ограничений
  - Схем: raw, public (через include_schemas=True)
"""

import asyncio
from logging.config import fileConfig

from alembic import context
from sqlalchemy import pool
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import async_engine_from_config

# Загружаем все модели, чтобы их метаданные были доступны для autogenerate
from src.db.models import Base  # noqa: F401 — side-effect: регистрация всех таблиц
from src.config import settings

# ---------------------------------------------------------------------------
# Конфигурация Alembic
# ---------------------------------------------------------------------------
config = context.config

# Подставляем DATABASE_URL из настроек приложения
# (переопределяет значение из alembic.ini)
config.set_main_option("sqlalchemy.url", settings.DATABASE_URL)

# Настройка логирования из alembic.ini
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

# Метаданные для autogenerate
target_metadata = Base.metadata


def include_object(obj, name, type_, reflected, compare_to):
    """
    Фильтр объектов для autogenerate.
    Включаем только таблицы в схемах 'raw' и 'public'.
    Исключаем системные таблицы PostgreSQL.
    """
    if type_ == "table":
        schema = getattr(obj, "schema", None) or "public"
        return schema in {"raw", "public"}
    return True


def run_migrations_offline() -> None:
    """
    Offline-режим: генерирует SQL-скрипт миграции без подключения к БД.
    Запуск: alembic upgrade head --sql > migration.sql
    """
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        include_schemas=True,
        include_object=include_object,
        compare_type=True,
        compare_server_default=True,
        render_as_batch=False,
    )

    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection: Connection) -> None:
    """Выполняет миграции в синхронном контексте (внутри asyncio-задачи)."""
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        include_schemas=True,
        include_object=include_object,
        compare_type=True,
        compare_server_default=True,
        render_as_batch=False,
    )

    with context.begin_transaction():
        context.run_migrations()


async def run_async_migrations() -> None:
    """
    Online-режим: применяет миграции через asyncpg-соединение.
    Используется по умолчанию при вызове: alembic upgrade head
    """
    # Используем NullPool для однократных миграций (не держим соединения)
    connectable = async_engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )

    async with connectable.connect() as connection:
        await connection.run_sync(do_run_migrations)

    await connectable.dispose()


def run_migrations_online() -> None:
    """Точка входа для online-режима: запускает asyncio event loop."""
    asyncio.run(run_async_migrations())


# ---------------------------------------------------------------------------
# Выбор режима
# ---------------------------------------------------------------------------
if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
